"""Admins change holidays and look at balances. Balances and the leave policy change only with leave.manage."""
from datetime import date, timedelta
from decimal import Decimal
from importlib import import_module
import json

import pytest
from django.db import connection

from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.hrms.services.leave_rules import today_ist
from .test_phase3_db import _make_employee, _make_user
from .test_protections import API, ask, browser, people, send  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def viewer(people):  # noqa: F811
    """An admin with exactly the access their role comes with."""
    user = _make_user(email='viewer@example.test', name='Viewer', role='admin')
    execute('INSERT INTO google_identities (user_id,subject,hosted_domain) VALUES (%s,%s,%s)', (user.id, str(user.id), 'example.test'))
    execute("""INSERT INTO user_permissions (user_id,permission_id,granted_by)
        SELECT %s,id,%s FROM permissions WHERE default_roles ? 'admin'""", (user.id, user.id))
    _make_employee(user.id)
    return user


def change(user, method, path, **values):
    return getattr(browser(user), method)(API + path, data=json.dumps(values, default=str), content_type='application/json')


def test_admin_changes_holidays_but_not_balances_or_the_policy(people, viewer):  # noqa: F811
    day = date(today_ist().year + 1, 1, 26)
    holiday = send(viewer, 'holidays', day=day, name='Republic Day')
    assert holiday.status_code == 201
    path = f"holidays/{holiday.json()['id']}"
    assert change(viewer, 'patch', path, day=day, name='Renamed').json()['name'] == 'Renamed'
    assert change(viewer, 'delete', path).status_code == 204
    before = browser(viewer).get(API + 'leave/settings').json()
    assert send(viewer, 'leave/ledger/corrections', employee_id=people['ids']['employee'], days=1, note='x').status_code == 403
    assert change(viewer, 'patch', 'leave/settings', leave_days=9).status_code == 403
    assert send(viewer, 'leave/jobs/credits', period=f'{day.year}-Q1').status_code == 403
    assert send(viewer, 'leave/birthdays', employee_id=people['ids']['employee']).status_code == 403
    assert browser(viewer).get(API + 'leave/settings').json() == before


def test_admin_sees_balances_but_no_requests_reasons_or_birthdays(people, viewer):  # noqa: F811
    request_id = ask(people, days=1)
    client = browser(viewer)
    rows = {row['employee_name']: row for row in client.get(API + 'leave/balances').json()}
    assert list(rows) == sorted(rows, key=str.lower) and {'employee', 'manager', 'Viewer'} <= set(rows)
    assert [Decimal(rows['employee'][key]) for key in ('available_balance', 'pending_days', 'remaining_after_pending')] == [10, 1, 9]
    assert Decimal(rows['other']['available_balance']) == 0  # No entries at all.
    employee_id = people['ids']['employee']
    one = client.get(f'{API}leave/balance?employee_id={employee_id}').json()
    assert (Decimal(one['available_balance']), Decimal(one['pending_days']), one['birthday_leave']) == (10, 1, None)
    assert client.get(API + 'leave/balance').json()['birthday_leave'] is not None  # Their own.
    assert [row['note'] for row in client.get(f'{API}leave/ledger?employee_id={employee_id}').json()] == ['Opening']
    assert client.get(f'{API}leave/requests/{request_id}').status_code == 403
    assert client.get(API + 'leave/requests?scope=all').status_code == 403


def test_balances_of_everyone_need_access_and_leave_out_people_who_left(people):  # noqa: F811
    for name in ('employee', 'manager'):
        assert browser(people[name]).get(API + 'leave/balances').status_code == 403
        assert browser(people[name]).get(f"{API}leave/balance?employee_id={people['ids']['other']}").status_code == 403
    execute('UPDATE employees SET left_on=%s WHERE id=%s', (today_ist() - timedelta(days=1), people['ids']['other']))
    names = {row['employee_name'] for row in browser(people['hr']).get(API + 'leave/balances').json()}
    assert 'other' not in names and {'hr', 'employee'} <= names


def test_holidays_are_only_added_for_this_year_and_the_next(people):  # noqa: F811
    year = today_ist().year
    for wrong in (year - 1, year + 2):
        assert send(people['hr'], 'holidays', day=date(wrong, 5, 1), name='x').status_code == 400
    old = fetch_one("INSERT INTO holidays (day,name) VALUES (%s,'Old') RETURNING id", (date(year - 1, 5, 1),))['id']
    # A saved holiday of another year can be renamed, or moved into the open years, but not to another closed one.
    assert change(people['hr'], 'patch', f'holidays/{old}', day=date(year - 1, 5, 1), name='Still old').status_code == 200
    assert change(people['hr'], 'patch', f'holidays/{old}', day=date(year - 1, 5, 2), name='x').status_code == 400
    assert change(people['hr'], 'patch', f'holidays/{old}', day=date(year, 5, 1), name='x').status_code == 200


def test_the_migration_gives_existing_accounts_the_new_access(people):  # noqa: F811
    migration, later, latest, policy, covers = (import_module(f'apps.common.db.migrations.{name}').Migration.operations[0] for name in (
        '0019_leave_access', '0026_leave_types_and_unpaid', '0033_every_leave_type_changes', '0047_leave_policy_2027',
        '0048_who_leave_covers'))
    accounts = {role: _make_user(email=f'old-{role}@example.test', name=role, role=role) for role in ('admin', 'hr', 'super_admin', 'employee')}
    # Someone who is no HR but was given leave.manage could already change holidays.
    execute("""INSERT INTO user_permissions (user_id,permission_id,granted_by)
        SELECT %s,id,%s FROM permissions WHERE key='leave.manage'""", (people['other'].id, people['hr'].id))
    with connection.cursor() as cursor:
        cursor.execute(covers.reverse_sql)
        cursor.execute(policy.reverse_sql)
        cursor.execute(latest.reverse_sql)
        cursor.execute(later.reverse_sql)  # It replaced a function that 0019 made.
        cursor.execute(migration.reverse_sql)
        cursor.execute(migration.sql)

    def held(user):
        return {row['key'] for row in fetch_all("""SELECT p.key FROM user_permissions up JOIN permissions p ON p.id=up.permission_id
            WHERE up.user_id=%s AND p.key IN ('leave.view','holidays.manage')""", (user.id,))}
    both = {'leave.view', 'holidays.manage'}
    assert [held(accounts[role]) for role in ('admin', 'hr', 'super_admin', 'employee')] == [both, both, both, set()]
    assert held(people['other']) == {'holidays.manage'}

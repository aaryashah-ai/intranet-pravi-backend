"""Ordinary leave, birthday and wedding anniversary can be changed, removed and brought back like every other leave type."""
from datetime import date, timedelta

import pytest
from django.core.management import call_command
from django.db import DatabaseError, connection, transaction
from django.db.migrations.loader import MigrationLoader

from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.db.rls import rls_context
from apps.common.tests.test_database_roles import become  # noqa: F401
from apps.hrms.services import accrual, calendar, leave_types, ledger, requests, special_days
from apps.hrms.services.leave_rules import today_ist
from apps.people.services import employees as people_service
from .test_added_leave_types import SICK, boss, credits, daily, on as on_day  # noqa: F401
from .test_protections import API, GRANT, admin, ask, browser, people, refused, send  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def on(on_day, monkeypatch):  # noqa: F811
    def set_day(*day):
        on_day(*day)
        monkeypatch.setattr(special_days, 'today_ist', lambda: date(*day))
    return set_day


@pytest.fixture
def dated(people, admin):  # noqa: F811
    """The employee was born on 14 June 1990 and married on 16 August 2025."""
    people_service.patch_employee(admin, people['ids']['employee'], {
        'date_of_birth': date(1990, 6, 14), 'wedding_date': date(2025, 8, 16)})
    return people['ids']['employee']


def standard(kind):
    return fetch_one('SELECT * FROM leave_types WHERE special=%s', (kind,))


def change(user, kind, **values):
    return leave_types.patch_type(user, standard(kind)['id'], values)


def dated_days(employee_id):
    return [(row['leave_type'], row['from_day']) for row in fetch_all(
        "SELECT leave_type,from_day FROM leave_requests WHERE leave_type<>'leave' AND employee_id=%s ORDER BY from_day", (employee_id,))]


def test_both_start_on_the_date_itself(people):  # noqa: F811
    shown = browser(people['employee']).get(API + 'leave/types').json()
    assert [(row['name'], row['special'], row['on_date'], row['leave_next_credit']) for row in shown] == [
        ('Birthday', 'birthday', True, None), ('Wedding anniversary', 'anniversary', True, None)]
    assert ledger.get_balance_summary(people['employee'])['types'] == []
    for row in shown:
        refused(400, calendar.preview_working_days, people['employee'], from_day=today_ist(), to_day=today_ist(), leave_type_id=row['id'])


def test_who_changes_and_who_removes(people, boss):  # noqa: F811
    address = f"{API}leave/types/{standard('birthday')['id']}"

    def patch(user, **values):
        return browser(user).patch(address, data=values, content_type='application/json').status_code
    assert patch(people['hr'], on_date=False, leave_days=2) == 200
    assert patch(people['employee'], on_date=True) == 403
    assert patch(boss, name='Cake day') == 400
    for path in (address, API + 'leave/types/ordinary'):
        assert browser(people['hr']).delete(path).status_code == 403
        assert browser(people['hr']).post(path + '/restore').status_code == 403
        assert browser(boss).delete(path).status_code == 204
    assert browser(boss).delete(address).status_code == 404
    assert browser(people['hr']).get(API + 'leave/settings').json()['leave_is_active'] is False
    assert [row['name'] for row in browser(people['hr']).get(API + 'leave/types/removed').json()] == ['Birthday']
    for path in (address, API + 'leave/types/ordinary'):
        assert browser(boss).post(path + '/restore').status_code == 200
    assert browser(boss).post(address + '/restore').status_code == 404
    assert browser(people['hr']).get(API + 'leave/types/removed').json() == []


def test_an_added_type_has_no_date_and_does_not_come_back(people, boss):  # noqa: F811
    sick = leave_types.create_type(boss, **SICK)
    refused(400, leave_types.patch_type, boss, sick['id'], {'on_date': True})
    leave_types.remove_type(boss, sick['id'])
    refused(404, leave_types.restore_type, boss, sick['id'])


def test_another_day_starts_with_the_next_year(people, boss, dated, on):  # noqa: F811
    on(2028, 3, 1)
    changed = change(boss, 'birthday', on_date=False, leave_days=2, leave_every='half_year', leave_credit_day=5)
    assert (changed['leave_next_credit'], changed['other_way_until'], changed['leave_now']) == (date(2029, 1, 5), date(2028, 12, 31), None)
    # This year everyone still gets the date itself.
    assert special_days.credit_upcoming_days(people['hr'], today=date(2028, 3, 1)).credited == 2
    assert dated_days(dated) == [('birthday', date(2028, 6, 14)), ('anniversary', date(2028, 8, 16))]
    birthday = standard('birthday')['id']
    daily(on, (2028, 7, 5), (2029, 1, 4))
    assert credits(people, birthday) == []
    daily(on, (2029, 1, 5), (2029, 7, 5))
    assert credits(people, birthday) == [('2029-H1', 2), ('2029-H2', 2)]
    special_days.credit_upcoming_days(people['hr'], today=date(2029, 1, 5))
    assert ('birthday', date(2029, 6, 14)) not in dated_days(dated)
    refused(409, special_days.credit_special_day, people['hr'], employee_id=dated, year=2029)
    summary = ledger.get_balance_summary(people['employee'])
    assert [(row['name'], row['available_balance']) for row in summary['types']] == [('Birthday', 4)]
    assert summary['birthday_leave'] is None and summary['anniversary_leave']['status'] == 'credited'


def test_going_back_to_the_date_keeps_the_days_of_this_year(people, boss, dated, on):  # noqa: F811
    on(2028, 3, 1)
    change(boss, 'birthday', on_date=False)
    assert change(boss, 'birthday', on_date=True)['other_way_until'] is None  # Nothing had started yet.
    change(boss, 'birthday', on_date=False)
    daily(on, (2029, 1, 1))
    changed = change(boss, 'birthday', on_date=True)
    assert (changed['leave_next_credit'], changed['other_way_until']) == (None, date(2029, 12, 31))
    birthday = standard('birthday')['id']
    assert credits(people, birthday) == [('2029', 1)]
    assert [row['name'] for row in ledger.get_balance_summary(people['employee'])['types']] == ['Birthday']
    special_days.credit_upcoming_days(people['hr'], today=date(2029, 1, 2))
    assert [kind for kind, _ in dated_days(dated)] == ['anniversary']
    on(2030, 1, 1)
    special_days.credit_upcoming_days(people['hr'], today=date(2030, 1, 1))
    daily(on, (2030, 1, 1))
    assert credits(people, birthday) == [('2029', 1)] and ('birthday', date(2030, 6, 14)) in dated_days(dated)
    assert ledger.get_balance_summary(people['employee'])['types'] == []


def test_only_people_with_the_date_get_days(people, boss, dated, on):  # noqa: F811
    on(2028, 3, 1)
    for kind in ('birthday', 'anniversary'):
        change(boss, kind, on_date=False)
    daily(on, (2029, 1, 1))
    given = fetch_all("SELECT employee_id,leave_type_id FROM leave_entries WHERE kind='quarter_credit' AND leave_type_id IS NOT NULL")
    assert {row['employee_id'] for row in given} == {dated} and len(given) == 2


def test_the_new_year_job_gives_them_too_and_the_first_anniversary_is_a_year_later(people, boss, dated, on):  # noqa: F811
    execute('UPDATE leave_types SET on_date=false, starts_on=%s WHERE special IS NOT NULL', (date(2025, 1, 1),))
    on(2026, 1, 1)
    accrual.run_year_start_rollover(people['hr'], closing_year=2025)
    assert credits(people, standard('anniversary')['id']) == credits(people, standard('birthday')['id']) == [('2026', 1)]
    for day, expected in (((2025, 1, 1), []), ((2026, 1, 1), [dated])):
        rows = [{'id': dated}]
        assert [row['id'] for row in accrual._with_date(rows, 'anniversary', day[0])] == expected


def test_days_in_the_balance_are_requested_like_other_leave(people, boss, dated, on):  # noqa: F811
    year = today_ist().year
    execute("UPDATE leave_types SET on_date=false, starts_on=%s WHERE special='birthday'", (date(year, 1, 1),))
    birthday = standard('birthday')['id']
    ledger.create_correction(people['hr'], employee_id=dated, days=1, note='x', leave_type_id=birthday)
    request_id = ask(people, leave_type_id=birthday)
    detail = requests.get_request_detail(people['employee'], request_id=request_id)
    assert (detail['leave_type'], detail['leave_type_name'], detail['unpaid_days']) == ('leave', 'Birthday', 0)


def test_a_removed_birthday_gives_nothing_and_the_anniversary_takes_the_shared_date(people, boss, admin, on):  # noqa: F811
    on(2028, 1, 1)
    people_service.patch_employee(admin, people['ids']['employee'], {'date_of_birth': date(1990, 8, 16), 'wedding_date': date(2015, 8, 16)})
    leave_types.remove_type(boss, standard('birthday')['id'])
    special_days.credit_upcoming_days(people['hr'], today=date(2028, 1, 1))
    assert dated_days(people['ids']['employee']) == [('anniversary', date(2028, 8, 16))]
    refused(409, special_days.credit_special_day, people['hr'], employee_id=people['ids']['employee'])
    assert ledger.get_balance_summary(people['employee'])['birthday_leave'] is None


def test_removed_ordinary_leave_is_not_given_or_requested_and_comes_back(people, boss, on):  # noqa: F811
    waiting = ask(people)
    leave_types.switch_ordinary(boss, active=False)
    summary = ledger.get_balance_summary(people['employee'])
    assert summary['leave_is_active'] is False and not ledger.list_balances(people['hr'])[0]['leave_is_active']
    start = today_ist() + timedelta(days=40)
    refused(400, requests.submit_leave_request, people['employee'], from_day=start, to_day=start + timedelta(days=6), reason='x')
    refused(400, ledger.create_correction, people['hr'], employee_id=people['ids']['employee'], days=1, note='x')
    assert requests.get_request_detail(people['employee'], request_id=waiting)['status'] == 'pending'
    daily(on, (2028, 4, 1))
    assert credits(people) == []
    refused(404, accrual.run_leave_credit, people['hr'], period='2028-Q2')
    on(2029, 1, 1)
    assert accrual.run_year_start_rollover(people['hr'], closing_year=2028)[1] is None
    leave_types.switch_ordinary(boss, active=True)
    leave_types.switch_ordinary(boss, active=True)
    assert ledger.get_balance_summary(people['employee'])['leave_is_active']
    daily(on, (2029, 1, 1))
    assert credits(people) == [('2029-Q1', 7)]
    changes = [row['new_value'] for row in fetch_all("SELECT new_value FROM audit_events WHERE entity='settings' ORDER BY id")]
    assert len(changes) == 2


def test_it_works_with_the_restricted_database_roles(people, boss, dated, become):  # noqa: F811
    year = today_ist().year
    execute("UPDATE leave_types SET on_date=false, starts_on=%s WHERE special='birthday'", (date(year, 1, 1),))
    birthday = standard('birthday')['id']
    become('pravi_jobs')
    call_command('credit_special_days', verbosity=0)
    accrual.run_leave_credit(people['hr'], period=str(year), leave_type_id=birthday, require_authz=False)
    execute('RESET ROLE')
    assert credits(people, birthday) == [(str(year), 1)]
    become('pravi_app')
    with rls_context(boss.id):
        change(boss, 'birthday', on_date=True)
        leave_types.remove_type(boss, birthday)
        leave_types.restore_type(boss, birthday)
        leave_types.switch_ordinary(boss, active=False)
        leave_types.switch_ordinary(boss, active=True)


def test_undoing_the_migration_stops_when_a_choice_would_be_lost(people, boss):  # noqa: F811
    migration = MigrationLoader(None).disk_migrations['database_schema', '0033_every_leave_type_changes'].operations[0]
    leave_types.remove_type(boss, standard('birthday')['id'])
    with pytest.raises(DatabaseError, match='changed or removed'), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(migration.reverse_sql)

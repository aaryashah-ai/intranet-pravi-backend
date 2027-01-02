"""Leave types that a super admin adds, each with its own balance, and the day of the month on which leave is given."""
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.core.management import call_command
from django.db import DatabaseError, connection, transaction
from django.db.migrations.loader import MigrationLoader

from apps.common import permissions as P
from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.db.rls import rls_context
from apps.common.services.actors import current_actor
from apps.common.tests.test_database_roles import become  # noqa: F401
from apps.hrms.services import accrual, approvals, calendar, leave_types, ledger, requests
from apps.hrms.services.leave_rules import today_ist
from apps.people.services import team_settings
from .test_phase3_db import _make_user
from .test_protections import API, GRANT, ask, browser, people, refused, send  # noqa: F401

pytestmark = pytest.mark.django_db
SICK = {'name': 'Sick leave', 'leave_days': 6, 'leave_every': 'year', 'leave_credit_day': 1, 'leave_carry_limit': 0, 'starts': 'now'}


@pytest.fixture
def on(monkeypatch):
    def set_day(*day):
        for module in (accrual, ledger, leave_types, team_settings):
            monkeypatch.setattr(module, 'today_ist', lambda: date(*day))
    return set_day


@pytest.fixture
def boss(people):  # noqa: F811
    user = _make_user(email='boss@example.test', name='boss', role='super_admin')
    for key in P.expand({'leave.manage', 'leave.types'}):
        execute(GRANT, (user.id, user.id, key))
    execute('INSERT INTO google_identities (user_id,subject,hosted_domain) VALUES (%s,%s,%s)', (user.id, str(user.id), 'example.test'))
    execute("UPDATE employees SET joined_on='2020-01-01'")
    people['boss'] = current_actor(user)
    return people['boss']


def add(boss, **values):
    return leave_types.create_type(boss, **{**SICK, **values})


def credits(people, type_id=None):  # noqa: F811
    return [(row['period'], float(row['days'])) for row in fetch_all(
        """SELECT period,days FROM leave_entries WHERE kind='quarter_credit' AND employee_id=%s
        AND leave_type_id IS NOT DISTINCT FROM %s ORDER BY created_at, period COLLATE "C" """, (people['ids']['employee'], type_id))]


def left(people, type_id):  # noqa: F811
    return next(float(row['remaining_after_pending']) for row in ledger.get_balance_summary(people['employee'])['types']
                if row['leave_type_id'] == type_id)


def daily(on, *days):
    for day in days:
        on(*day)
        call_command('credit_leave', verbosity=0)
        call_command('credit_leave', verbosity=0)


def test_only_someone_with_the_access_adds_renames_and_removes(people, boss):  # noqa: F811
    assert send(people['hr'], 'leave/types', **SICK).status_code == 403  # Changing the policy is not enough.
    created = send(boss, 'leave/types', **SICK)
    assert created.status_code == 201
    address = f"{API}leave/types/{created.json()['id']}"

    def patch(user, **values):
        return browser(user).patch(address, data=values, content_type='application/json').status_code
    assert patch(people['hr'], leave_days=8, leave_credit_day=15) == 200  # The numbers are part of the policy.
    assert patch(people['hr'], name='Medical') == patch(people['employee'], leave_days=9) == 403
    assert patch(boss, name='Medical') == 200
    assert browser(people['hr']).delete(address).status_code == 403
    for key in P.expand({'leave.types'}):  # Passed on.
        execute(GRANT, (people['hr'].id, boss.id, key))
    assert browser(people['hr']).delete(address).status_code == 204
    assert [row['name'] for row in browser(people['employee']).get(API + 'leave/types').json()
            if not row['special'] and not row['per_occasion']] == []
    actions = {row['action'] for row in fetch_all("SELECT action FROM audit_events WHERE entity='leave_types'")}
    assert actions == {'leave_type.created', 'leave_types.updated', 'leave_type.removed'}


@pytest.mark.parametrize(('values', 'status'), [
    ({'name': ' '}, 400), ({'name': 'LEAVE'}, 409), ({'name': 'birthday'}, 409), ({'leave_days': 121}, 422),
    ({'leave_days': 0.3}, 422), ({'leave_every': 'month', 'leave_days': 11}, 400), ({'leave_credit_day': 29}, 422),
    ({'leave_credit_day': 0}, 422), ({'leave_carry_limit': -1}, 422), ({'starts': 'later'}, 422), ({'leave_days': 0}, 201),
])
def test_what_a_type_can_be(people, boss, values, status):  # noqa: F811
    assert send(boss, 'leave/types', **{**SICK, **values}).status_code == status


def test_names_are_unique_until_a_type_is_removed(people, boss):  # noqa: F811
    first = add(boss)
    refused(409, add, boss, name=' sick  LEAVE ')
    leave_types.remove_type(boss, first['id'])
    assert add(boss)['id'] != first['id']


def test_each_type_has_its_own_balance_and_unpaid_days(people, boss):  # noqa: F811
    sick = add(boss)
    assert left(people, sick['id']) == 6
    start = today_ist() + timedelta(days=14)
    start += timedelta(days=-start.weekday() % 7)
    values = {'from_day': start, 'to_day': start + timedelta(days=8), 'reason': 'x', 'leave_type_id': sick['id']}
    assert calendar.preview_working_days(people['employee'], **{k: v for k, v in values.items() if k != 'reason'})['unpaid_days'] == 1
    refused(422, requests.submit_leave_request, people['employee'], **values)
    sent = requests.submit_leave_request(people['employee'], accept_unpaid=Decimal(1), **values)
    assert (sent['leave_type_name'], sent['unpaid_days']) == ('Sick leave', 1)
    detail = approvals.get_approval_detail(people['manager'], request_id=sent['id'])
    assert (detail['leave_type_name'], detail['applicant_available_balance']) == ('Sick leave', 6)
    approvals.approve_leave_request(people['manager'], request_id=sent['id'])
    summary = ledger.get_balance_summary(people['employee'])
    kind, = summary['types']
    assert (kind['available_balance'], kind['total_taken'], kind['unpaid_days']) == (0, 6, 1)
    assert (summary['available_balance'], summary['total_taken'], summary['unpaid_days']) == (10, 0, 0)  # Ordinary leave.
    requests.cancel_leave_request(people['hr'], request_id=sent['id'])
    assert left(people, sick['id']) == 6
    ledger.create_correction(people['hr'], employee_id=people['ids']['employee'], days=Decimal(-2), note='x', leave_type_id=sick['id'])
    assert left(people, sick['id']) == 4 and ledger.get_balance_summary(people['employee'])['available_balance'] == 10


def test_only_a_super_admin_changes_their_own_balance(people, boss, become):  # noqa: F811
    own = fetch_one("INSERT INTO employees (user_id,job_title,joined_on,phone,personal_email,address) VALUES (%s,'x','2020-01-01','x','x','x') RETURNING id", (boss.id,))['id']
    sick = add(boss)
    become('pravi_app')
    with rls_context(boss.id):
        ledger.create_correction(boss, employee_id=own, days=Decimal(3), note='x')
        ledger.create_correction(boss, employee_id=own, days=Decimal(-1), note='x')
        ledger.create_correction(boss, employee_id=own, days=Decimal(-2), note='x', leave_type_id=sick['id'])
        summary = ledger.get_balance_summary(boss)
    execute('RESET ROLE')
    assert (summary['available_balance'], summary['types'][0]['available_balance']) == (2, 4)
    assert fetch_all("SELECT id FROM notifications WHERE user_id=%s", (boss.id,)) == []  # They know it already.
    assert len(fetch_all("SELECT id FROM audit_events WHERE action='leave_entry.correction_created' AND actor_id=%s", (boss.id,))) == 3
    execute("UPDATE users SET role='hr' WHERE id=%s", (boss.id,))  # A role that was taken away counts at once.
    refused(403, ledger.create_correction, boss, employee_id=own, days=Decimal(1), note='x')


def test_messages_and_copied_people_do_not_get_the_type(people, boss):  # noqa: F811
    request_id = ask(people, leave_type_id=add(boss)['id'], cc_employee_ids=[people['ids']['other']])
    approvals.approve_leave_request(people['manager'], request_id=request_id)
    text = str(fetch_all('SELECT subject,body,data::text FROM email_outbox')) + str(fetch_all('SELECT title FROM notifications'))
    assert 'Sick' not in text
    copied = requests.get_request_detail(people['other'], request_id=request_id)
    assert copied['leave_type_name'] is None and copied['leave_type_id'] is None


def test_a_removed_type_cannot_be_requested_but_its_requests_are_still_decided(people, boss):  # noqa: F811
    sick = add(boss)
    waiting = ask(people, leave_type_id=sick['id'])
    leave_types.remove_type(boss, sick['id'])
    refused(404, requests.submit_leave_request, people['employee'], from_day=today_ist() + timedelta(days=30),
            to_day=today_ist() + timedelta(days=36), reason='x', leave_type_id=sick['id'])
    done = approvals.approve_leave_request(people['manager'], request_id=waiting)
    assert (done['status'], done['leave_type_name'], done['unpaid_days']) == ('approved', 'Sick leave', 0)


def test_the_first_days_come_now_or_with_the_next_period(people, boss, on):  # noqa: F811
    on(2028, 4, 10)
    now, later = add(boss, name='Now', leave_every='quarter'), add(boss, name='Later', leave_every='quarter', starts='next')
    assert (now['leave_next_credit'], later['leave_next_credit']) == (date(2028, 7, 1), date(2028, 7, 1))
    assert credits(people, now['id']) == [('2028-Q2', 6)] and credits(people, later['id']) == []
    daily(on, (2028, 4, 11), (2028, 7, 1), (2028, 7, 2))
    assert credits(people, now['id']) == [('2028-Q2', 6), ('2028-Q3', 6)]
    assert credits(people, later['id']) == [('2028-Q3', 6)]
    shown = {row['name']: row['leave_next_credit'] for row in leave_types.list_types()
             if not row['special'] and not row['per_occasion']}
    assert shown == {'Now': date(2028, 10, 1), 'Later': date(2028, 10, 1)}


def test_unused_days_of_a_type_end_with_the_year(people, boss, on):  # noqa: F811
    on(2028, 4, 10)
    sick = add(boss, leave_carry_limit=2)
    execute("ALTER TABLE leave_entries DISABLE TRIGGER USER")
    execute("UPDATE leave_entries SET created_at='2028-04-10'")
    execute("ALTER TABLE leave_entries ENABLE TRIGGER USER")
    on(2029, 1, 1)
    accrual.run_year_start_rollover(people['hr'], closing_year=2028)
    assert left(people, sick['id']) == 8  # Two carried over and six new ones.


@pytest.mark.parametrize('day', [1, 2, 15, 28])
def test_leave_is_given_on_the_chosen_day_and_once(people, boss, on, day):  # noqa: F811
    on(2028, 1, 1)
    team_settings.patch_leave_numbers(people['hr'], {'leave_credit_day': day})
    daily(on, *((2028, 1, d) for d in range(1, day)))
    assert credits(people) == []
    if day > 1:
        refused(400, accrual.run_leave_credit, people['hr'], period='2028-Q1')  # Not before its day, also by hand.
    daily(on, (2028, 1, day), (2028, 1, 28), (2028, 2, day), (2028, 3, day), (2028, 4, 28))
    assert credits(people) == [('2028-Q1', 7), ('2028-Q2', 7)]


def test_a_missed_or_moved_day_is_made_up_without_giving_days_to_new_people(people, boss, on):  # noqa: F811
    on(2028, 1, 1)
    team_settings.patch_leave_numbers(people['hr'], {'leave_credit_day': 25})
    daily(on, (2028, 1, 20))
    assert credits(people) == []
    saved = team_settings.patch_leave_numbers(people['hr'], {'leave_credit_day': 10})
    daily(on, (2028, 1, 21))
    assert credits(people) == [('2028-Q1', 7)]
    on(2028, 1, 22)
    assert team_settings.patch_leave_numbers(people['hr'], {'leave_credit_day': 28})['leave_next_credit'] == date(2028, 4, 28)
    assert saved['leave_credit_day'] == 10
    given = fetch_one("SELECT COUNT(*) AS n FROM leave_entries WHERE kind='quarter_credit'")['n']
    execute("INSERT INTO employees (user_id,job_title,joined_on,phone,personal_email,address) VALUES (%s,'x','2028-01-12','x','x','x')", (boss.id,))
    team_settings.patch_leave_numbers(people['hr'], {'leave_credit_day': 10})
    daily(on, (2028, 1, 23), (2028, 2, 10))
    # Someone who joined during the quarter gets their part of it, once: 80 of its 91 days.
    assert fetch_one("SELECT COUNT(*) AS n FROM leave_entries WHERE kind='quarter_credit'")['n'] == given + 1
    assert fetch_one("SELECT days FROM leave_entries e JOIN employees p ON p.id=e.employee_id WHERE p.user_id=%s",
                     (boss.id,))['days'] == 6


def test_the_new_year_credit_waits_for_its_day(people, boss, on):  # noqa: F811
    on(2028, 12, 1)
    team_settings.patch_leave_numbers(people['hr'], {'leave_credit_day': 5})
    on(2029, 1, 1)
    assert accrual.run_year_start_rollover(people['hr'], closing_year=2028)[1] is None
    call_command('process_leave_year_end', year=2028, with_q1=True, verbosity=0)
    assert credits(people) == []
    daily(on, (2029, 1, 5))
    assert credits(people) == [('2029-Q1', 7)]


def test_it_works_with_the_restricted_database_role(people, boss, become):  # noqa: F811
    become('pravi_app')
    with rls_context(boss.id):
        sick = add(boss)
    with rls_context(people['employee'].id):
        request_id = ask(people, leave_type_id=sick['id'])
        assert left(people, sick['id']) == 5
    with rls_context(people['manager'].id):
        approvals.approve_leave_request(people['manager'], request_id=request_id)
    become('pravi_jobs')
    call_command('credit_leave', verbosity=0)
    execute('RESET ROLE')
    assert fetch_one("SELECT days FROM leave_entries WHERE kind='leave_taken' AND leave_type_id=%s", (sick['id'],))['days'] == -1


def test_super_admins_get_the_access_and_it_needs_leave_manage(people, boss):  # noqa: F811
    from apps.common.services.accounts import set_user_permission
    for key in P.expand({'people.manage'}):
        execute(GRANT, (boss.id, boss.id, key))
    boss = current_actor(boss)
    refused(400, set_user_permission, boss, target_user_id=people['other'].id, permission_key='leave.types', enabled=True)
    for key in ('leave.manage', 'leave.types'):
        set_user_permission(boss, target_user_id=people['other'].id, permission_key=key, enabled=True)
    refused(400, set_user_permission, boss, target_user_id=people['other'].id, permission_key='leave.manage', enabled=False)
    row = fetch_one("SELECT default_roles::text AS roles FROM permissions WHERE key='leave.types'")
    assert row['roles'] == '["super_admin"]'


def test_undoing_the_migration_never_loses_an_added_type(people, boss):  # noqa: F811
    migration = MigrationLoader(None).disk_migrations['database_schema', '0026_leave_types_and_unpaid'].operations[0]
    add(boss)
    with pytest.raises(DatabaseError, match='added leave types'), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(migration.reverse_sql)
    assert 'Sick leave' in {row['name'] for row in leave_types.list_types()}

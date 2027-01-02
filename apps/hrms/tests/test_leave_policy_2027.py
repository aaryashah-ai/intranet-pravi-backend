"""Leave policy 1.1: occasion leave without a balance, carrying over, joining and leaving part way, half a day approved."""
from datetime import date, timedelta
from decimal import Decimal
from importlib import import_module

import pytest
from django.core.management import call_command
from django.db import connection

from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.db.rls import rls_context
from apps.common.tests.test_database_roles import become  # noqa: F401
from apps.hrms.services import accrual, approvals, leave_types, ledger, requests
from apps.hrms.services.leave_rules import calculate_working_days, part_of_period, today_ist
from apps.hrms.services import calendar, special_days
from apps.people.services import team_settings
from .test_added_leave_types import boss, credits, daily, on  # noqa: F401
from .test_protections import API, GRANT, ask, browser, people, refused, send  # noqa: F401

pytestmark = pytest.mark.django_db


def kind(name):
    return fetch_one('SELECT * FROM leave_types WHERE name=%s', (name,))


def balance(people):  # noqa: F811
    return ledger.get_balance_summary(people['employee'])


def test_the_policy_types_are_there(people):  # noqa: F811
    listed = {row['name']: (row['per_occasion'], float(row['leave_days'])) for row in leave_types.list_types() if not row['special']}
    assert listed == {'Bereavement': (True, 3), 'Comp Off': (True, 1), 'Maternity': (True, 0), 'Paternity': (True, 6),
                      'Work From Home': (True, 6)}
    shown = balance(people)
    assert shown['types'] == []
    assert {row['name']: row['year_left'] for row in shown['occasion_types']} == {
        'Bereavement': None, 'Comp Off': None, 'Maternity': None, 'Paternity': None, 'Work From Home': 12}
    assert shown['carry_limit'] is None


def test_occasion_leave_is_asked_for_and_approved_but_has_no_balance(people):  # noqa: F811
    bereavement = kind('Bereavement')['id']
    refused(400, ask, people, days=8, leave_type_id=bereavement)  # More than three days at a time.
    request_id = ask(people, days=2, leave_type_id=bereavement)
    assert requests.get_request_detail(people['employee'], request_id=request_id)['unpaid_days'] == 0
    done = approvals.approve_leave_request(people['manager'], request_id=request_id)
    assert (done['status'], done['unpaid_days']) == ('approved', 0)
    requests.cancel_leave_request(people['hr'], request_id=request_id)
    assert fetch_all('SELECT id FROM leave_entries WHERE leave_type_id=%s', (bereavement,)) == []
    assert balance(people)['available_balance'] == Decimal(10)
    ask(people, offset=40, days=2, leave_type_id=bereavement)  # Another occasion.
    refused(400, ledger.create_correction, people['hr'], employee_id=people['ids']['employee'], days=1, note='x',
            leave_type_id=bereavement)
    refused(404, accrual.run_leave_credit, people['hr'], period=str(today_ist().year), leave_type_id=bereavement)


def test_only_the_name_and_days_of_an_occasion_type_change_and_it_comes_back(people, boss):  # noqa: F811
    paternity = kind('Paternity')['id']
    assert leave_types.patch_type(boss, paternity, {'leave_days': 10})['leave_days'] == 10
    refused(400, leave_types.patch_type, boss, paternity, {'leave_carry_limit': 3})
    leave_types.remove_type(boss, paternity)
    assert [row['name'] for row in leave_types.list_removed()] == ['Paternity']
    assert leave_types.restore_type(boss, paternity)['name'] == 'Paternity'


def test_unused_personal_leave_is_all_carried_over(people):  # noqa: F811
    year = today_ist().year
    accrual.run_year_end_expiry(people['hr'], year=year, today=date(year + 1, 1, 1))
    assert fetch_all("SELECT id FROM leave_entries WHERE kind='year_end_expiry'") == []


def test_a_limit_can_be_set_and_taken_away_again(people):  # noqa: F811
    assert team_settings.patch_leave_numbers(people['hr'], {'leave_carry_limit': 5})['leave_carry_limit'] == 5
    assert balance(people)['carry_limit'] == 5
    assert team_settings.patch_leave_numbers(people['hr'], {'leave_carry_limit': None})['leave_carry_limit'] is None


def test_half_days_round_to_the_nearest():
    quarter = (date(2028, 1, 1), date(2028, 3, 31))
    assert part_of_period(Decimal(7), date(2028, 2, 15), quarter[1], *quarter) == Decimal('3.5')
    assert part_of_period(Decimal(7), *quarter, *quarter) == Decimal(7)


def joiner(people, day):  # noqa: F811
    execute('UPDATE employees SET joined_on=%s WHERE id=%s', (day, people['ids']['other']))


def held(people, person='other'):  # noqa: F811
    return Decimal(ledger.get_balance_summary(people[person])['available_balance'])


def test_someone_who_joins_part_way_gets_that_part(people, boss, on):  # noqa: F811
    joiner(people, date(2028, 2, 15))
    on(2028, 1, 1)
    daily(on, (2028, 1, 1))
    assert held(people) == 0
    daily(on, (2028, 2, 14))
    assert held(people) == 0
    daily(on, (2028, 2, 15), (2028, 2, 16))
    assert held(people) == Decimal('3.5')  # 46 of the 91 days of the quarter.
    daily(on, (2028, 4, 1))
    assert held(people) == Decimal('10.5')


def test_a_last_working_day_works_out_the_quarter_again(people, boss, on):  # noqa: F811
    on(2028, 1, 1)
    daily(on, (2028, 1, 1))
    assert held(people) == 7

    def leaves_on(day):
        execute('UPDATE employees SET left_on=%s WHERE id=%s', (day, people['ids']['other']))
        daily(on, (2028, 2, 1))
        return held(people)
    assert leaves_on(date(2028, 2, 14)) == Decimal('3.5')
    assert leaves_on(date(2028, 2, 14)) == Decimal('3.5')  # Safe to repeat.
    assert leaves_on(date(2028, 3, 31)) == 7
    assert leaves_on(None) == 7


def test_the_jobs_role_can_do_all_of_it(people, boss, become):  # noqa: F811
    year = today_ist().year
    joiner(people, date(year, 1, 2))
    execute('UPDATE employees SET left_on=%s WHERE id=%s', (today_ist(), people['ids']['employee']))
    accrual.run_leave_credit(people['hr'], period=f'{year}-Q1', today=date(year, 1, 1), require_authz=False)
    become('pravi_jobs')
    call_command('credit_leave', verbosity=0)


@pytest.mark.parametrize('half', ['first_half', 'second_half'])
def test_half_of_a_one_day_request_can_be_approved(people, half):  # noqa: F811
    request_id = ask(people)
    asked = fetch_one('SELECT from_day FROM leave_requests WHERE id=%s', (request_id,))['from_day']
    url = f'leave/approvals/{request_id}/calculate-part'
    preview = send(people['manager'], url, from_day=asked, to_day=asked, day_part=half).json()
    assert Decimal(preview['working_days']) == Decimal('0.5')
    approve = f'leave/approvals/{request_id}/approve'
    assert send(people['manager'], approve, from_day=asked, to_day=asked, day_part=half).status_code == 400  # Says why.
    done = send(people['manager'], approve, from_day=asked, to_day=asked, day_part=half, decision_note='Morning needed').json()
    assert (done['status'], done['day_part'], Decimal(done['days']), Decimal(done['asked_days'])) == ('approved', half, Decimal('0.5'), 1)
    assert balance(people)['available_balance'] == Decimal('9.5')


def test_half_of_more_than_one_day_is_refused(people):  # noqa: F811
    request_id = ask(people, days=8)
    first = fetch_one('SELECT from_day FROM leave_requests WHERE id=%s', (request_id,))['from_day']
    assert send(people['manager'], f'leave/approvals/{request_id}/calculate-part', from_day=first, to_day=first,
                day_part='first_half').status_code == 400


def test_the_migration_gives_back_booked_days_and_expired_days(people):  # noqa: F811
    migration = import_module('apps.common.db.migrations.0047_leave_policy_2027').Migration.operations[0]
    later = import_module('apps.common.db.migrations.0048_who_leave_covers').Migration.operations[0]
    with connection.cursor() as cursor:
        cursor.execute(later.reverse_sql)
        cursor.execute(migration.reverse_sql)
    ahead, ids = today_ist() + timedelta(days=30), people['ids']

    def leave(person, kind, first, last, status='approved'):
        return fetch_one("""INSERT INTO leave_requests (employee_id,leave_type,from_day,to_day,days,reason,approver_id,status,decided_by,decided_at)
            VALUES (%s,%s,%s,%s,1,'x',%s,%s,%s,%s) RETURNING id""", (
                ids[person], kind, first, last, ids['manager'], status,
                *((people['hr'].id, 'now') if status == 'approved' else (None, None))))['id']
    booked, past = leave('employee', 'birthday', ahead, ahead), leave('other', 'birthday', *[today_ist() - timedelta(days=1)] * 2)
    # Counted without the day inside it, so that day has to stay.
    inside = leave('hr', 'birthday', ahead, ahead)
    leave('hr', 'leave', ahead - timedelta(days=1), ahead + timedelta(days=1), 'pending')
    execute("""INSERT INTO leave_entries (employee_id,days,kind,period,note,created_by) VALUES (%s,-4,'year_end_expiry','2026','x',%s)""",
            (ids['employee'], people['hr'].id))
    with connection.cursor() as cursor:
        cursor.execute(migration.sql)
        cursor.execute(later.sql)
    status = {row['id']: row['status'] for row in fetch_all('SELECT id,status FROM leave_requests')}
    assert (status[booked], status[past], status[inside]) == ('cancelled', 'approved', 'approved')
    assert balance(people)['available_balance'] == Decimal(10)  # The four days came back.


# The weekly off

def test_the_second_and_fourth_saturday_are_off_until_a_super_admin_changes_it(people, boss):  # noqa: F811
    # January 2028 begins on a Saturday: 1, 15 and 29 are worked, 8 and 22 are off, and so is every Sunday.
    month = calculate_working_days(date(2028, 1, 1), date(2028, 1, 31), {})
    off = [row.day.day for row in month.excluded_days]
    assert off == [2, 8, 9, 16, 22, 23, 30] and month.working_days == 24

    def count():
        return calendar.preview_working_days(people['employee'], from_day=date(2028, 1, 7), to_day=date(2028, 1, 10))['working_days']
    assert count() == 2  # Friday and Monday.
    refused(403, team_settings.patch_leave_numbers, people['hr'], {'saturdays_off': [1]})
    assert team_settings.patch_leave_numbers(people['hr'], {'saturdays_off': [4, 2, 2]})['saturdays_off'] == [2, 4]  # No change.
    assert team_settings.patch_leave_numbers(boss, {'saturdays_off': []})['saturdays_off'] == []
    assert count() == 3
    assert send(boss, 'leave/calculate-days', from_day=date(2028, 1, 7), to_day=date(2028, 1, 10)).status_code == 200
    url = f'{API}leave/calendar?from_day=2028-01-01&to_day=2028-01-31'
    assert browser(people['employee']).get(url).json()['saturdays_off'] == []
    assert browser(boss).patch(API + 'leave/settings', data={'saturdays_off': [6]},
                               content_type='application/json').status_code == 422


# Who it covers

def group(people, value, person='employee'):  # noqa: F811
    execute('UPDATE employees SET leave_group=%s WHERE id=%s', (value, people['ids'][person]))


def open_to(people):  # noqa: F811
    return [row['name'] for row in balance(people)['occasion_types']]


def test_who_may_ask_for_what(people):  # noqa: F811
    group(people, 'intern')
    assert open_to(people) == ['Bereavement', 'Comp Off', 'Maternity', 'Paternity']
    refused(400, ask, people, leave_type_id=kind('Work From Home')['id'])
    for outside in ('support', 'short_intern'):
        group(people, outside)
        assert open_to(people) == ['Maternity']  # The law gives it to everyone.
        refused(400, ask, people, leave_type_id=kind('Bereavement')['id'])
        assert balance(people)['annual_entitlement'] == 0
        assert balance(people)['birthday_leave'] is None
        assert special_days.find_own_day(people['employee'], today_ist())['status'] == 'none'
        refused(422, special_days.credit_special_day, people['hr'], employee_id=people['ids']['employee'])
    # What was credited by hand can still be used, and the rest is unpaid.
    ask(people)


def test_who_the_policy_does_not_cover_gets_no_credit_and_gives_the_quarter_back(people, boss, on):  # noqa: F811
    group(people, 'support', 'other')
    on(2028, 1, 1)
    daily(on, (2028, 1, 1))
    assert held(people) == 0 and held(people, 'manager') == 7
    group(people, 'consultant', 'other')
    group(people, 'short_intern', 'manager')
    daily(on, (2028, 1, 2))
    assert held(people, 'manager') == 0
    assert held(people) == 0  # Was not there to be given this quarter's days.
    group(people, 'consultant', 'manager')
    daily(on, (2028, 1, 3))
    assert held(people, 'manager') == 7
    group(people, 'support', 'manager')
    daily(on, (2028, 4, 1))
    assert held(people, 'manager') == 7  # The first quarter was theirs, and the second gave nothing.


def test_nobody_changes_whether_the_policy_covers_themselves(people, boss):  # noqa: F811
    address = f"/api/v1/people/employees/{people['ids']['hr']}/"
    execute(GRANT, (people['hr'].id, people['hr'].id, 'people.read'))
    execute(GRANT, (people['hr'].id, people['hr'].id, 'people.update'))
    response = browser(people['hr']).patch(address, data={'leave_group': 'support'}, content_type='application/json')
    assert response.status_code == 403
    mine = f"/api/v1/people/employees/{people['ids']['employee']}/"
    response = browser(people['hr']).patch(mine, data={'leave_group': 'intern'}, content_type='application/json')
    assert (response.status_code, response.json()['leave_group']) == (200, 'intern')


# Work from home

def test_work_from_home_has_a_limit_each_time_and_each_year(people):  # noqa: F811
    wfh = kind('Work From Home')['id']
    refused(400, ask, people, days=12, leave_type_id=wfh)  # More than six at a time.
    first = date(today_ist().year + 1, 3, 1)

    def request(start, length):
        day = start + timedelta(days=(-start.weekday()) % 7)  # A Monday.
        return requests.submit_leave_request(people['employee'], from_day=day, to_day=day + timedelta(days=length - 1),
                                             reason='x', leave_type_id=wfh)
    assert request(first, 5)['unpaid_days'] == 0
    request(first + timedelta(days=30), 5)
    refused(400, request, first + timedelta(days=60), 3)  # Two are left.
    request(first + timedelta(days=60), 2)
    assert balance(people)['available_balance'] == Decimal(10)
    assert fetch_all('SELECT id FROM leave_entries WHERE leave_type_id=%s', (wfh,)) == []


def test_working_from_home_is_not_being_away(people):  # noqa: F811
    today = today_ist()
    start = today
    while calculate_working_days(start, start, {}).working_days == 0:
        start += timedelta(days=1)
    request_id = requests.submit_leave_request(people['manager'], from_day=start, to_day=start, reason='x',
                                               leave_type_id=kind('Work From Home')['id'])['id']
    execute("UPDATE leave_requests SET status='approved', decided_by=%s, decided_at=now() WHERE id=%s",
            (people['hr'].id, request_id))
    assert fetch_one('SELECT app_on_approved_leave(%s,%s) AS away', (people['ids']['manager'], start))['away'] is False
    row, = calendar.get_calendar_feed(people['manager'], from_day=start, to_day=start)['leaves']
    assert row['working'] is True and row['leave_type_name'] == 'Work From Home'
    seen = {person['employee_name']: person['away'] for person in calendar.get_team_today(people['manager'])['people']}
    assert seen.get('manager') is False

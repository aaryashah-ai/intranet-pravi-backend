"""How often leave is given can change, without anyone getting days twice or missing some."""
import json
from datetime import date
from decimal import Decimal

import pytest
from django.core.management import call_command

from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.hrms.services import accrual, ledger
from apps.hrms.tests.test_protections import people, refused  # noqa: F401
from apps.people.services import team_settings

pytestmark = pytest.mark.django_db


@pytest.fixture
def on(monkeypatch):
    """Sets today's date for the leave policy, the credits and the balance."""
    def set_day(day):
        for module in (accrual, ledger, team_settings):
            monkeypatch.setattr(module, 'today_ist', lambda: day)
    return set_day


@pytest.fixture
def staff(people):  # noqa: F811
    execute("UPDATE employees SET joined_on='2020-01-01'")
    return people


def run_months(on, year, months):
    for month in months:
        on(date(year, month, 1))
        for _ in range(2):  # The job repeats every hour of that day.
            call_command('credit_leave', month=f'{year}-{month:02}', verbosity=0)


def credits(people):  # noqa: F811
    return [(row['period'], float(row['days'])) for row in fetch_all(
        "SELECT period,days FROM leave_entries WHERE kind='quarter_credit' AND employee_id=%s ORDER BY period COLLATE \"C\"",
        (people['ids']['employee'],))]


def change(people, **values):  # noqa: F811
    return team_settings.patch_leave_numbers(people['hr'], values)


@pytest.mark.parametrize(('every', 'days', 'expected'), [
    ('month', 2.5, ['2028', 12, 30]), ('quarter', 7, ['2028', 4, 28]),
    ('half_year', 14, ['2028', 2, 28]), ('year', 28, ['2028', 1, 28]),
])
def test_each_schedule_gives_its_days_once(staff, on, every, days, expected):
    execute('UPDATE settings SET leave_every=%s, leave_days=%s', (every, days))
    run_months(on, 2028, range(1, 13))
    given = credits(staff)
    assert [given[0][0][:4], len(given), sum(days for _, days in given)] == expected
    summary = ledger.get_balance_summary(staff['employee'])
    assert (summary['credit_days'], summary['credit_every'], summary['annual_entitlement']) == (
        Decimal(str(days)), every, Decimal(expected[2]))


def test_quarterly_to_monthly_waits_for_the_quarter_to_end(staff, on):
    run_months(on, 2028, [1])
    on(date(2028, 2, 10))
    saved = change(staff, leave_days=2.5, leave_every='month')
    assert (saved['leave_days'], saved['leave_every']) == (2.5, 'month')
    assert saved['leave_now'] == {'days': 7, 'every': 'quarter', 'until': date(2028, 3, 31)}
    run_months(on, 2028, range(2, 7))
    assert credits(staff) == [('2028-04', 2.5), ('2028-05', 2.5), ('2028-06', 2.5), ('2028-Q1', 7)]
    assert team_settings.company_view()['leave_now'] is None


def test_monthly_to_yearly_keeps_giving_months_until_the_new_year(staff, on):
    execute("UPDATE settings SET leave_every='month', leave_days=2")
    run_months(on, 2028, [1, 2])
    change(staff, leave_days=24, leave_every='year')
    run_months(on, 2028, range(3, 13))
    on(date(2029, 1, 1))
    accrual.run_year_start_rollover(staff['hr'], closing_year=2028)
    run_months(on, 2029, [2, 3])
    given = credits(staff)
    assert len(given) == 13 and given[-1] == ('2029', 24) and {days for _, days in given[:-1]} == {2}


def test_going_back_before_the_start_forgets_the_new_schedule(staff, on):
    on(date(2028, 2, 10))
    change(staff, leave_days=2, leave_every='month')
    change(staff, leave_days=3)  # Still the monthly number.
    assert team_settings.company_view()['leave_now']['days'] == 7
    assert change(staff, leave_days=8, leave_every='quarter')['leave_now'] is None
    run_months(on, 2028, [3, 4])
    assert credits(staff) == [('2028-Q2', 8)]


def test_a_period_already_covered_is_never_credited_again(staff, on):
    execute("UPDATE settings SET leave_every='month', leave_days=2")
    run_months(on, 2028, [1, 2])
    execute("UPDATE settings SET leave_every='quarter', leave_days=7")
    on(date(2028, 3, 1))
    assert accrual.run_leave_credit(staff['hr'], period='2028-Q1').created_entries == 0
    refused(400, accrual.run_leave_credit, staff['hr'], period='2028-03')
    assert len(credits(staff)) == 2


def test_most_days_follow_the_schedule(staff, on):
    on(date(2028, 2, 10))
    refused(400, change, staff, leave_days=30.5)
    refused(400, change, staff, leave_every='month', leave_days=11)
    assert change(staff, leave_every='year', leave_days=120)['leave_days'] == 120
    refused(400, change, staff, leave_every='month')


def test_teams_with_their_own_number_stop_a_new_schedule(staff, on):
    team = fetch_one("""INSERT INTO teams (department_id,name) SELECT id,'Research' FROM departments LIMIT 1 RETURNING id""")
    if team is None:
        team = fetch_one("""WITH d AS (INSERT INTO departments (name) VALUES ('Work') RETURNING id)
            INSERT INTO teams (department_id,name) SELECT id,'Research' FROM d RETURNING id""")
    execute('INSERT INTO team_settings (team_id,leave_days,updated_by) VALUES (%s,9,%s)', (team['id'], staff['hr'].id))
    on(date(2028, 2, 10))
    refused(409, change, staff, leave_every='month', leave_days=2)
    assert change(staff, leave_days=8)['leave_days'] == 8


def test_the_change_is_in_the_audit_log(staff, on):
    on(date(2028, 2, 10))
    change(staff, leave_days=2.5, leave_every='month')
    row = fetch_one("SELECT new_value::text FROM audit_events WHERE action='settings.updated'")
    assert json.loads(row['new_value']) == {'leave_next_days': 2.5, 'leave_next_every': 'month', 'leave_next_from': '2028-04-01'}

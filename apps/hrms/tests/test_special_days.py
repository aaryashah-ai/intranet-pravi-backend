"""The daily job gives birthday and wedding anniversary days: on the date itself, once a year, outside the balance."""
from datetime import date, timedelta
from decimal import Decimal
from io import StringIO

import pytest
from django.core.management import CommandError, call_command
from django.db import DatabaseError, IntegrityError, transaction

from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.hrms.services import holidays, ledger, requests, special_days
from apps.hrms.services.leave_rules import today_ist
from apps.people.services import employees as people_service
from .test_protections import API, admin, browser, people, refused, send  # noqa: F401

pytestmark = pytest.mark.django_db
YEAR = today_ist().year
# The job credits the days still to come, so it runs as if the year had just begun.
NEW_YEAR = date(YEAR, 1, 1)


def weekday(month, number, day=10):
    """The first such weekday (0 is Monday) from this day of the month on."""
    first = date(YEAR, month, day)
    return first + timedelta(days=(number - first.weekday()) % 7)


WEDNESDAY, THURSDAY, SATURDAY = weekday(6, 2), weekday(8, 3), weekday(9, 5)


@pytest.fixture(autouse=True)
def joined(people):  # noqa: F811
    execute('UPDATE employees SET joined_on=%s', (date(YEAR - 1, 1, 1),))


def dates(people, admin, born=None, wed=None, person='employee'):  # noqa: F811
    people_service.patch_employee(admin, people['ids'][person], {
        'date_of_birth': born and born.replace(year=1990), 'wedding_date': wed and wed.replace(year=2015)})


def run(people, today=NEW_YEAR):  # noqa: F811
    return special_days.credit_upcoming_days(people['hr'], today=today)


def given(people, person='employee'):  # noqa: F811
    return [(row['leave_type'], row['from_day']) for row in fetch_all(
        "SELECT leave_type,from_day FROM leave_requests WHERE employee_id=%s AND status='approved' AND leave_type<>'leave' ORDER BY from_day",
        (people['ids'][person],))]


def on_leave(people, day, status='approved'):  # noqa: F811
    return fetch_one("""INSERT INTO leave_requests (employee_id,from_day,to_day,days,reason,approver_id,status,decided_by,decided_at)
        VALUES (%s,%s,%s,1,'Private reason',%s,%s,%s,%s) RETURNING id""", (
            people['ids']['employee'], day, day, people['ids']['manager'], status,
            *((people['manager'].id, 'now') if status == 'approved' else (None, None))))['id']


def anniversary(people, **values):  # noqa: F811
    return special_days.credit_special_day(
        people['hr'], employee_id=people['ids']['employee'], leave_type='anniversary', **values)


def test_job_gives_both_days_once_and_leaves_the_balance_alone(people, admin):  # noqa: F811
    dates(people, admin, WEDNESDAY, THURSDAY)
    before = ledger.get_balance_summary(people['employee'])['available_balance']
    assert run(people) == special_days.CreditResult(credited=2, skipped_for_leave=0, failed=0)
    assert run(people).credited == 0
    assert given(people) == [('birthday', WEDNESDAY), ('anniversary', THURSDAY)]
    after = ledger.get_balance_summary(people['employee'])
    assert after['available_balance'] == before == Decimal(10)
    assert after['anniversary_leave'] == {'status': 'credited', 'day': THURSDAY}
    assert fetch_all("SELECT id FROM leave_entries WHERE request_id IS NOT NULL") == []
    assert given(people, 'other') == []  # No dates on record.


def test_no_day_off_on_a_weekend_or_holiday_and_none_instead(people, admin):  # noqa: F811
    execute("INSERT INTO holidays (day,name) VALUES (%s,'Festival')", (WEDNESDAY,))
    dates(people, admin, WEDNESDAY, SATURDAY)
    assert run(people).credited == 0 and given(people) == []
    refused(422, anniversary, people)
    shown = ledger.get_balance_summary(people['employee'])
    assert (shown['birthday_leave']['status'], shown['anniversary_leave']['status']) == ('day_off', 'day_off')


@pytest.mark.parametrize('status', ['approved', 'pending'])
def test_existing_leave_is_left_alone_and_hr_is_told_once(people, admin, status):  # noqa: F811
    dates(people, admin, wed=THURSDAY)
    leave = on_leave(people, THURSDAY, status)
    execute('DELETE FROM notifications')
    assert run(people).skipped_for_leave == run(people).skipped_for_leave == 1
    assert given(people) == []
    messages = fetch_all('SELECT channel,to_email,subject,body FROM email_outbox ORDER BY channel')
    assert [(m['channel'], m['to_email']) for m in messages] == [('email', people['hr'].email), ('slack', people['hr'].email)]
    text = str(messages) + str(fetch_all('SELECT title,link FROM notifications'))
    assert 'wedding anniversary' in text and 'Private reason' not in text and str(THURSDAY) not in text and '2015' not in text
    # Once the leave is gone, the next run gives the day.
    execute("UPDATE leave_requests SET status='cancelled' WHERE id=%s", (leave,))
    assert run(people).credited == 1


def test_both_on_one_date_is_one_day_off(people, admin):  # noqa: F811
    dates(people, admin, WEDNESDAY, WEDNESDAY)
    assert run(people).credited == 1 and given(people) == [('birthday', WEDNESDAY)]
    refused(409, anniversary, people)
    assert ledger.get_balance_summary(people['employee'])['anniversary_leave'] == {'status': 'on_birthday', 'day': WEDNESDAY}


def test_first_anniversary_is_a_year_after_the_wedding(people, admin):  # noqa: F811
    # Written directly, because the profile refuses a wedding that is still to come when the test runs early in the year.
    from apps.people.queries import employees
    record = employees.get_record(people['ids']['employee'])
    employees.update(people['ids']['employee'], {**record, 'wedding_date': THURSDAY})
    assert run(people).credited == 0
    refused(422, anniversary, people)
    assert ledger.get_balance_summary(people['employee'])['anniversary_leave'] == {'status': 'too_early', 'day': None}


def test_a_date_that_has_passed_is_left_to_hr(people, admin):  # noqa: F811
    dates(people, admin, WEDNESDAY, THURSDAY)
    assert run(people, today=THURSDAY).credited == 1  # Today still counts.
    assert given(people) == [('anniversary', THURSDAY)]
    special_days.credit_special_day(people['hr'], employee_id=people['ids']['employee'])
    assert len(given(people)) == 2


def test_new_date_or_day_taken_back_does_not_give_a_second_one(people, admin):  # noqa: F811
    dates(people, admin, wed=THURSDAY)
    run(people)
    dates(people, admin, wed=THURSDAY + timedelta(days=1))
    assert run(people).credited == 0 and given(people) == [('anniversary', THURSDAY)]
    leave = fetch_one("SELECT id FROM leave_requests WHERE leave_type='anniversary'")['id']
    refused(403, requests.cancel_leave_request, people['employee'], request_id=leave)
    requests.cancel_leave_request(people['hr'], request_id=leave)
    assert run(people).credited == 0 and given(people) == []
    anniversary(people)
    assert given(people) == [('anniversary', THURSDAY + timedelta(days=1))]
    refused(409, anniversary, people)


def test_only_days_someone_works_here(people, admin):  # noqa: F811
    dates(people, admin, WEDNESDAY, THURSDAY)
    execute('UPDATE employees SET joined_on=%s WHERE id=%s', (WEDNESDAY + timedelta(days=1), people['ids']['employee']))
    run(people)
    assert given(people) == [('anniversary', THURSDAY)]
    dates(people, admin, WEDNESDAY, person='other')
    execute('UPDATE users SET is_active=false WHERE id=%s', (people['other'].id,))
    assert run(people).credited == 0


def test_one_failure_does_not_hold_back_the_others(people, admin, monkeypatch):  # noqa: F811
    for person in ('employee', 'other', 'manager'):
        dates(people, admin, WEDNESDAY, person=person)
    execute('UPDATE employees SET date_of_birth_enc=%s WHERE id=%s', ('broken', people['ids']['other']))
    result = run(people)
    assert (result.credited, result.failed) == (2, 1) and given(people) and given(people, 'other') == []
    with pytest.raises(CommandError, match='1 people'):
        call_command('credit_special_days', stdout=StringIO())


def test_job_credits_hr_who_cannot_credit_themselves(people, admin):  # noqa: F811
    dates(people, admin, WEDNESDAY, person='hr')
    refused(403, special_days.credit_special_day, people['hr'], employee_id=people['ids']['hr'])
    execute('UPDATE employees SET manager_id=%s WHERE id=%s', (people['ids']['manager'], people['ids']['hr']))
    assert run(people).credited == 1 and given(people, 'hr') == [('birthday', WEDNESDAY)]


def test_who_sees_the_anniversary(people, admin):  # noqa: F811
    dates(people, admin, wed=THURSDAY)
    run(people)
    url = f'{API}leave/calendar?from_day={THURSDAY}&to_day={THURSDAY}'
    for person, seen in (('employee', 1), ('manager', 1), ('hr', 1), ('other', 0)):
        response = browser(people[person]).get(url)
        assert [row['leave_type'] for row in response.json()['birthdays']] == ['anniversary'] * seen
        assert '2015' not in response.content.decode()
    client = browser(people['employee'])
    assert client.get(API + 'leave/requests').json() == []
    kept, = client.get(API + 'leave/requests?leave_type=anniversary').json()
    assert kept['from_day'] == str(THURSDAY)
    assert fetch_one('SELECT title FROM notifications')['title'] == f'Wedding anniversary leave credited for {THURSDAY.day} {THURSDAY:%b %Y}'
    around = {'from_day': THURSDAY - timedelta(days=1), 'to_day': THURSDAY}
    preview = send(people['employee'], 'leave/calculate-days', **around).json()
    assert (Decimal(preview['working_days']), preview['excluded_days'][0]['name']) == (1, 'Your wedding anniversary')


def test_anniversary_through_the_api(people, admin):  # noqa: F811
    dates(people, admin, wed=THURSDAY)
    values = {'employee_id': people['ids']['employee'], 'leave_type': 'anniversary', 'year': YEAR}
    assert send(people['manager'], 'leave/birthdays', **values).status_code == 403
    created = send(people['hr'], 'leave/birthdays', **values)
    assert (created.status_code, created.json()['leave_type'], created.json()['from_day']) == (201, 'anniversary', str(THURSDAY))
    assert send(people['hr'], 'leave/birthdays', **{**values, 'leave_type': 'leave'}).status_code == 422
    assert send(people['employee'], 'leave/requests', leave_type='anniversary', from_day=THURSDAY, to_day=THURSDAY,
                reason='x').status_code == 422
    event = fetch_one("SELECT new_value::text AS v FROM audit_events WHERE action='leave_request.anniversary_credited'")['v']
    assert str(THURSDAY) not in event and '2015' not in event


def test_database_refuses_a_waiting_or_second_anniversary(people):  # noqa: F811
    insert = """INSERT INTO leave_requests (employee_id,leave_type,from_day,to_day,days,reason,approver_id,status,decided_by,decided_at)
        VALUES (%s,'anniversary',%s,%s,1,'x',%s,%s,%s,%s)"""
    ids = people['ids']
    with pytest.raises(IntegrityError), transaction.atomic():
        execute(insert, (ids['employee'], THURSDAY, THURSDAY, ids['manager'], 'pending', None, None))
    done = ('approved', people['hr'].id, 'now')
    execute(insert, (ids['employee'], THURSDAY, THURSDAY, ids['manager'], *done))
    with pytest.raises(IntegrityError), transaction.atomic():
        execute(insert, (ids['employee'], WEDNESDAY, WEDNESDAY, ids['manager'], *done))


def test_migration_does_not_go_back_over_wedding_dates(people, admin):  # noqa: F811
    from .test_leave_types import SCHEMA
    dates(people, admin, wed=THURSDAY)
    with pytest.raises(DatabaseError, match='would lose them'), transaction.atomic():
        execute((SCHEMA / '0021_wedding_anniversary_down.sql').read_text(encoding='utf-8'), None)


def test_new_holiday_does_not_move_a_credited_day(people, admin):  # noqa: F811
    dates(people, admin, wed=THURSDAY)
    run(people)
    holidays.create_holiday(people['hr'], day=THURSDAY, name='Festival')
    assert run(people).credited == 0 and given(people) == [('anniversary', THURSDAY)]


def test_dashboard_shows_everyone_the_coming_days_without_the_year(people, admin):  # noqa: F811
    today = today_ist()
    soon, far = today + timedelta(days=3), today + timedelta(days=40)
    # 28 February, so that no year is a problem for the dates below.
    fixed = [day.replace(day=28) if (day.month, day.day) == (2, 29) else day for day in (soon, today, far)]
    dates(people, admin, fixed[0], fixed[1])
    dates(people, admin, fixed[2], person='other')
    seen = [('anniversary', str(fixed[1])), ('birthday', str(fixed[0]))]
    for person in ('employee', 'manager', 'hr', 'other'):
        response = browser(people[person]).get(API + 'leave/celebrations')
        assert [(row['leave_type'], row['day']) for row in response.json()] == seen
        assert '1990' not in response.content.decode() and '2015' not in response.content.decode()
        assert {key for row in response.json() for key in row} == {'employee_id', 'employee_name', 'day', 'leave_type'}
    # Someone who left is no longer shown.
    execute('UPDATE employees SET left_on=%s WHERE id=%s', (today - timedelta(days=1), people['ids']['employee']))
    assert browser(people['other']).get(API + 'leave/celebrations').json() == []


def test_dashboard_looks_into_the_new_year(people, admin):  # noqa: F811
    dates(people, admin, date(2000, 1, 5), date(2000, 12, 28))
    rows = special_days.list_celebrations(today=date(YEAR, 12, 20))
    assert [(row['leave_type'], row['day']) for row in rows] == [
        ('anniversary', date(YEAR, 12, 28)), ('birthday', date(YEAR + 1, 1, 5))]

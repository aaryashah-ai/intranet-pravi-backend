"""Birthday leave is one approved day a year that never touches the leave balance."""
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from django.core import mail
from django.core.management import call_command
from django.db import DatabaseError, IntegrityError, transaction

from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.hrms.queries import settings as settings_queries
from apps.hrms.services import approvals, holidays, ledger, requests
from apps.hrms.services.leave_rules import birthday_month_is_open, first_day_back, today_ist
from apps.people.services import employees as people_service
from .test_phase3_db import _next_weekday
from .test_protections import API, admin, ask, browser, people, refused, send  # noqa: F401

pytestmark = pytest.mark.django_db
SCHEMA = Path(__file__).resolve().parents[2] / 'common' / 'db' / 'schema'


@pytest.fixture
def day():
    return _next_weekday(today_ist() + timedelta(days=40))


@pytest.fixture
def born(people, admin, day):  # noqa: F811
    people_service.patch_employee(admin, people['ids']['employee'], {'date_of_birth': date(1995, day.month, 1)})


def birthday(people, day, person='employee', **changes):  # noqa: F811
    return requests.submit_leave_request(
        people[person], from_day=day, to_day=changes.pop('to_day', day), leave_type='birthday', **changes)['id']


def balance(people):  # noqa: F811
    summary = ledger.get_balance_summary(people['employee'])
    return summary['available_balance'], summary['remaining_after_pending']


def test_birthday_leave_never_changes_the_balance(people, born, day):  # noqa: F811
    before = (Decimal(10), Decimal(10))
    request_id = birthday(people, day)
    assert balance(people) == before
    approvals.approve_leave_request(people['manager'], request_id=request_id)
    assert balance(people) == before
    requests.cancel_leave_request(people['employee'], request_id=request_id)
    assert balance(people) == before
    assert fetch_all('SELECT id FROM leave_entries WHERE request_id=%s', (request_id,)) == []


def test_birthday_leave_needs_no_balance(people, born, day):  # noqa: F811
    ledger.create_correction(people['hr'], employee_id=people['ids']['employee'], days=Decimal(-10), note='Empty')
    approvals.approve_leave_request(people['manager'], request_id=birthday(people, day))
    refused(422, ask, people, offset=60)


def test_birthday_requests_that_break_a_rule_are_refused(people, born, day, admin):  # noqa: F811
    refused(400, birthday, people, day, to_day=day + timedelta(days=1))
    other_month = _next_weekday((day.replace(day=1) + timedelta(days=32)).replace(day=1))
    refused(422, birthday, people, other_month)
    refused(422, birthday, people, day, person='other')  # No date of birth on record.
    saturday = day + timedelta(days=5 - day.weekday())
    refused(400, birthday, people, saturday)
    holidays.create_holiday(people['hr'], day=day, name='Holiday')
    refused(400, birthday, people, day)


def test_only_one_birthday_leave_a_year_but_a_rejected_day_can_be_asked_again(people, born, day):  # noqa: F811
    first = birthday(people, day)
    second_day = next(d for n in range(1, 28) if (d := day.replace(day=n)).weekday() < 5 and d != day)
    refused(409, requests._check_birthday, people['ids']['employee'], second_day, second_day)
    with pytest.raises(IntegrityError), transaction.atomic():
        execute("""INSERT INTO leave_requests (employee_id,leave_type,from_day,to_day,days,reason,approver_id)
            SELECT employee_id,leave_type,%s,%s,1,'x',approver_id FROM leave_requests WHERE id=%s""",
                (second_day, second_day, first))
    approvals.reject_leave_request(people['manager'], request_id=first, decision_note='Busy')
    assert birthday(people, day) != first


def test_api_accepts_the_type_and_keeps_old_calls_working(people, born, day):  # noqa: F811
    created = send(people['employee'], 'leave/requests', leave_type='birthday', from_day=day, to_day=day)
    assert (created.status_code, created.json()['leave_type']) == (201, 'birthday')
    later = day + timedelta(days=7)
    assert send(people['employee'], 'leave/requests', from_day=later, to_day=later).status_code == 400  # No reason.
    normal = send(people['employee'], 'leave/requests', from_day=later, to_day=later, reason='Trip')
    assert normal.json()['leave_type'] == 'leave'
    assert send(people['employee'], 'leave/requests', leave_type='sick', from_day=day, to_day=day).status_code == 422
    client = browser(people['employee'])
    assert [row['leave_type'] for row in client.get(API + 'leave/requests?leave_type=birthday').json()] == ['birthday']
    assert client.get(API + 'leave/dashboard').status_code == 200
    detail = client.get(API + f"leave/requests/{created.json()['id']}").json()
    assert (detail['leave_type'], detail['reason']) == ('birthday', 'Birthday leave')
    queue = browser(people['manager']).get(API + 'leave/approvals').json()
    assert {row['leave_type'] for row in queue} == {'birthday', 'leave'}


def test_balance_shows_birthday_leave_without_the_date_of_birth(people, admin):  # noqa: F811
    today = today_ist()
    client = browser(people['employee'])

    def shown():
        return client.get(API + 'leave/balance').json()['birthday_leave']
    assert shown() == {'available': False, 'status': 'no_date_of_birth', 'month': None}
    people_service.patch_employee(admin, people['ids']['employee'], {'date_of_birth': date(1995, today.month, 3)})
    assert shown() == {'available': birthday_month_is_open(today.month, today), 'status': 'not_used', 'month': today.month}
    execute("""INSERT INTO leave_requests (employee_id,leave_type,from_day,to_day,days,reason,approver_id)
        VALUES (%s,'birthday',%s,%s,1,'x',%s)""", (people['ids']['employee'], today, today, people['ids']['manager']))
    assert shown() == {'available': False, 'status': 'pending', 'month': today.month}
    assert '1995' not in client.get(API + 'leave/balance').content.decode()


def test_messages_name_birthday_leave_only_to_those_who_decide(people, born, day):  # noqa: F811
    request_id = birthday(people, day, cc_employee_ids=[people['ids']['other']])
    approvals.approve_leave_request(people['manager'], request_id=request_id)
    rows = fetch_all('SELECT to_email,cc_emails::text AS cc,channel,subject,body FROM email_outbox')
    assert all('birthday' in row['body'] for row in rows if row['to_email'] != people['other'].email)
    copied = [row for row in rows if row['to_email'] == people['other'].email]
    assert sorted(row['channel'] for row in copied) == ['email', 'email', 'slack', 'slack']
    assert not any('birthday' in (row['subject'] + row['body']).lower() for row in copied)
    assert all(row['cc'] == '[]' for row in rows)
    titles = fetch_all('SELECT title FROM notifications WHERE user_id=%s', (people['other'].id,))
    assert len(titles) == 2 and not any('birthday' in row['title'].lower() for row in titles)
    detail = browser(people['other']).get(API + f'leave/requests/{request_id}').json()
    assert (detail['leave_type'], detail['reason']) == (None, None)


def test_approver_email_reaches_the_testers(people, settings):  # noqa: F811
    settings.SMTP_HOST, settings.EMAIL_FROM = 'smtp.example.test', 'intranet@example.test'
    settings.EMAIL_REDIRECT_TO = ('tester@example.test',)
    ask(people)
    call_command('send_messages')
    message, = mail.outbox
    assert message.to == ['tester@example.test'] and message.subject.startswith(f"[For {people['manager'].email}]")
    assert 'medical' not in message.body


def test_normal_leave_still_copies_people_on_one_email(people):  # noqa: F811
    ask(people, cc_employee_ids=[people['ids']['other']])
    emails = fetch_all("SELECT to_email,cc_emails::text AS cc FROM email_outbox WHERE channel='email'")
    assert [(row['to_email'], people['other'].email in row['cc']) for row in emails] == [(people['manager'].email, True)]


def test_migration_cannot_be_reversed_while_birthday_leave_exists(people, born, day):  # noqa: F811
    birthday(people, day)
    down = (SCHEMA / '0012_leave_types_down.sql').read_text(encoding='utf-8')
    with pytest.raises(DatabaseError, match='Birthday leave exists'), transaction.atomic():
        execute(down, None)


@pytest.mark.parametrize('month,today,expected', [
    (12, date(2026, 12, 29), True), (11, date(2026, 12, 5), True), (11, date(2026, 12, 29), False),
    (12, date(2027, 1, 3), True), (1, date(2027, 2, 9), False), (2, date(2028, 3, 7), True),
])
def test_birthday_month_stays_open_as_long_as_backdating_allows(month, today, expected):
    assert birthday_month_is_open(month, today) is expected


def test_first_day_back_skips_weekends_holidays_and_following_leave():
    friday, monday = date(2027, 1, 8), date(2027, 1, 11)
    assert first_day_back(friday, [(friday, friday)], []) == monday
    assert first_day_back(friday, [(friday, friday), (monday, monday)], [date(2027, 1, 12)]) == date(2027, 1, 13)


def test_missing_employee_has_no_leave_numbers(people):  # noqa: F811
    with pytest.raises(RuntimeError):
        settings_queries.get_employee_leave_settings(people['hr'].id)

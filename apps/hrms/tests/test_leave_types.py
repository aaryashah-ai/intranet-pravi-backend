"""Birthday leave is credited by someone with leave.manage, for the exact birthday, and never uses the balance."""
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from django.core import mail
from django.core.management import call_command
from django.db import DatabaseError, IntegrityError, transaction

from apps.common import permissions as P
from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.hrms.queries import settings as settings_queries
from apps.hrms.services import approvals, calendar, holidays, ledger, requests, special_days
from apps.hrms.services.leave_rules import date_in_year, first_day_back, is_weekend, today_ist
from apps.people.services import employees as people_service
from apps.people.services import team_settings
from .test_phase3_db import _make_user
from .test_protections import API, GRANT, admin, ask, browser, people, refused, send  # noqa: F401

pytestmark = pytest.mark.django_db
SCHEMA = Path(__file__).resolve().parents[2] / 'common' / 'db' / 'schema'


@pytest.fixture
def day():
    """A Wednesday next year, so there are working days on both sides of it."""
    first = date(today_ist().year + 1, 6, 10)
    return first + timedelta(days=(2 - first.weekday()) % 7)


@pytest.fixture
def born(people, admin, day):  # noqa: F811
    set_birthday(people, admin, date(1995, day.month, day.day))


def set_birthday(people, admin, born_on, person='employee'):  # noqa: F811
    people_service.patch_employee(admin, people['ids'][person], {'date_of_birth': born_on})


def credit(people, day, person='employee', by='hr'):  # noqa: F811
    return special_days.credit_special_day(people[by], employee_id=people['ids'][person], year=day.year)


def balance(people):  # noqa: F811
    return ledger.get_balance_summary(people['employee'])['available_balance']


def test_credit_gives_exactly_the_birthday_and_leaves_the_balance_alone(people, born, day):  # noqa: F811
    leave = credit(people, day)
    assert (leave['from_day'], leave['to_day'], leave['days'], leave['status']) == (day, day, 1, 'approved')
    assert balance(people) == Decimal(10)
    requests.cancel_leave_request(people['hr'], request_id=leave['id'])
    assert balance(people) == Decimal(10)
    assert fetch_all('SELECT id FROM leave_entries WHERE request_id=%s', (leave['id'],)) == []
    assert credit(people, day)['id'] != leave['id']  # It can be credited again.


def test_only_leave_management_permission_may_credit_whatever_the_role(people, born, day):  # noqa: F811
    for person in ('employee', 'manager', 'other'):
        refused(403, credit, people, day, by=person)
        assert send(people[person], 'leave/birthdays', employee_id=people['ids']['employee'], year=day.year).status_code == 403
    for key in P.expand({'leave.manage'}):  # Still has the employee role.
        execute(GRANT, (people['other'].id, people['hr'].id, key))
    created = send(people['other'], 'leave/birthdays', employee_id=people['ids']['employee'], year=day.year)
    assert (created.status_code, created.json()['leave_type'], created.json()['from_day']) == (201, 'birthday', str(day))


def test_employees_cannot_request_birthday_leave(people, born, day):  # noqa: F811
    response = send(people['employee'], 'leave/requests', leave_type='birthday', from_day=day, to_day=day, reason='x')
    assert response.status_code == 422
    assert fetch_all('SELECT id FROM leave_requests') == []
    with pytest.raises(IntegrityError), transaction.atomic():
        execute("""INSERT INTO leave_requests (employee_id,leave_type,from_day,to_day,days,reason,approver_id)
            VALUES (%s,'birthday',%s,%s,1,'x',%s)""", (people['ids']['employee'], day, day, people['ids']['manager']))


def test_nobody_credits_or_takes_back_their_own(people, born, admin, day):  # noqa: F811
    set_birthday(people, admin, date(1990, day.month, day.day), 'hr')
    refused(403, credit, people, day, person='hr')
    leave = credit(people, day)
    refused(403, requests.cancel_leave_request, people['employee'], request_id=leave['id'])


def test_credits_that_break_a_rule_are_refused(people, admin, day):  # noqa: F811
    refused(422, credit, people, day)  # No date of birth on record.
    sunday = day + timedelta(days=4)
    set_birthday(people, admin, date(1995, sunday.month, sunday.day))
    refused(422, credit, people, day)
    set_birthday(people, admin, date(1995, day.month, day.day))
    refused(400, special_days.credit_special_day, people['hr'], employee_id=people['ids']['employee'], year=day.year + 1)
    refused(404, special_days.credit_special_day, people['hr'], employee_id=people['hr'].id)
    holiday = holidays.create_holiday(people['hr'], day=day, name='Holiday')
    refused(422, credit, people, day)
    holidays.delete_holiday(people['hr'], holiday_id=holiday['id'])
    credit(people, day)
    refused(409, credit, people, day)
    execute('UPDATE employees SET left_on=%s WHERE id=%s', (today_ist(), people['ids']['employee']))
    refused(422, credit, people, day)


def test_leave_already_on_the_birthday_must_be_cancelled_first(people, born, day):  # noqa: F811
    requests.submit_leave_request(people['employee'], from_day=day, to_day=day, reason='Trip')
    refused(409, credit, people, day)


def test_leave_across_the_birthday_does_not_count_that_day(people, born, day):  # noqa: F811
    credit(people, day)
    around = {'from_day': day - timedelta(days=1), 'to_day': day + timedelta(days=1)}
    preview = send(people['employee'], 'leave/calculate-days', **around).json()
    assert (Decimal(preview['working_days']), preview['excluded_days'][0]['name']) == (2, 'Your birthday')
    assert Decimal(send(people['other'], 'leave/calculate-days', **around).json()['working_days']) == 3
    assert requests.submit_leave_request(people['employee'], reason='Trip', **around)['days'] == 2
    refused(400, requests.submit_leave_request, people['employee'], from_day=day, to_day=day, reason='Trip')


def test_managers_and_hr_see_credited_birthdays_without_the_year(people, born, day):  # noqa: F811
    url = f'{API}leave/calendar?from_day={day}&to_day={day}'
    def off(person):
        return [row['on_leave'] for row in browser(people[person]).get(url).json()['birthdays']]
    assert off('manager') == [False]  # Everyone sees the birthday, and nobody is on leave for it yet.
    credit(people, day)
    assert off('other') == []  # Not in their team, so not in their calendar at all.
    response = browser(people['manager']).get(url)
    assert response.json()['birthdays'] == [
        {'employee_id': str(people['ids']['employee']), 'employee_name': 'employee', 'day': str(day),
         'leave_type': 'birthday', 'on_leave': True}]
    assert response.json()['leaves'] == [] and '1995' not in response.content.decode()
    execute('UPDATE users SET is_active=false WHERE id=%s', (people['employee'].id,))
    assert browser(people['manager']).get(url).json()['birthdays'] == []


def test_balance_shows_birthday_leave_without_the_year(people, admin):  # noqa: F811
    client, today = browser(people['employee']), today_ist()

    def shown():
        return client.get(API + 'leave/balance').json()['birthday_leave']
    assert shown() == {'status': 'no_date_of_birth', 'day': None}
    set_birthday(people, admin, today.replace(year=1995))
    this_year = str(date_in_year(today.year, today.replace(year=1995)))
    # The test also runs on weekends.
    assert shown() == {'status': 'day_off' if is_weekend(today) else 'not_credited', 'day': this_year}
    execute("""INSERT INTO leave_requests (employee_id,leave_type,from_day,to_day,days,reason,approver_id,status,decided_by,decided_at)
        VALUES (%s,'birthday',%s,%s,1,'x',%s,'approved',%s,now())""",
            (people['ids']['employee'], this_year, this_year, people['ids']['manager'], people['hr'].id))
    assert shown() == {'status': 'credited', 'day': this_year}
    assert {row['employee_name']: row['leave_type'] for row in calendar.get_team_today(people['employee'])['people']} == {
        'employee': 'birthday'}


def test_credit_tells_the_employee_and_stays_out_of_approvals(people, born, day):  # noqa: F811
    credit(people, day)
    assert {row['to_email'] for row in fetch_all('SELECT to_email FROM email_outbox')} == {people['employee'].email}
    assert fetch_one('SELECT title FROM notifications')['title'] == f'Birthday leave credited for {day.day} {day:%b %Y}'
    assert browser(people['hr']).get(API + 'leave/approvals?status=approved').json() == []
    event = fetch_one("SELECT new_value::text AS v FROM audit_events WHERE action='leave_request.birthday_credited'")['v']
    assert str(day) not in event and '1995' not in event


def test_someone_without_an_employee_record_can_credit(people, born, day):  # noqa: F811
    owner = _make_user(email='plain@example.test', name='Plain', role='admin', grant_leave_manage=True)
    leave = special_days.credit_special_day(owner, employee_id=people['ids']['employee'], year=day.year)
    assert leave['approver_id'] == people['ids']['manager'] and leave['decided_by'] == owner.id


def test_leave_type_filter(people, born, day):  # noqa: F811
    credit(people, day)
    ask(people)
    client = browser(people['employee'])
    for kind in ('birthday', 'leave'):
        assert [row['leave_type'] for row in client.get(f'{API}leave/requests?leave_type={kind}').json()] == [kind]
    # Lists of requests offer "withdraw", which is refused for a credited birthday.
    assert [row['leave_type'] for row in client.get(f'{API}leave/requests').json()] == ['leave']
    assert [row['leave_type'] for row in browser(people['hr']).get(f'{API}leave/requests?scope=all').json()] == ['leave']
    assert client.get(API + 'leave/dashboard').status_code == 200


def test_company_leave_numbers_can_be_changed_at_the_leave_address(people, admin, monkeypatch):  # noqa: F811
    execute('INSERT INTO google_identities (user_id,subject,hosted_domain) VALUES (%s,%s,%s)', (admin.id, str(admin.id), 'example.test'))
    values = {'leave_days': 6.5, 'leave_every': 'quarter', 'leave_credit_day': 5, 'leave_carry_limit': 10, 'escalate_after_days': 3}
    monkeypatch.setattr(team_settings, 'today_ist', lambda: date(2028, 2, 10))
    now = {'leave_is_active': True, 'leave_now': None, 'leave_next_credit': '2028-04-05', 'saturdays_off': [2, 4]}

    def save(user, **changes):
        return browser(user).patch(API + 'leave/settings', data=changes, content_type='application/json')
    assert save(people['manager'], **values).status_code == 403
    assert save(people['hr'], **values).json() == {**values, **now}
    assert save(admin, **{**values, 'leave_carry_limit': 12}).json() == {**values, 'leave_carry_limit': 12, **now}
    values['leave_carry_limit'] = 12
    assert browser(people['employee']).get(API + 'leave/settings').json() == {**values, **now}
    assert save(admin, leave_days=99).status_code == 400
    assert save(admin, leave_days=6.3).status_code == save(admin, leave_every='week').status_code == 422
    assert [save(admin, leave_credit_day=day).status_code for day in (0, 29, 1.5, 28)] == [422, 422, 422, 200]


def test_approver_email_reaches_the_testers(people, settings):  # noqa: F811
    settings.SMTP_HOST, settings.EMAIL_FROM = 'smtp.example.test', 'intranet@example.test'
    settings.EMAIL_REDIRECT_TO = ('tester@example.test',)
    ask(people)
    call_command('send_messages')
    message, = mail.outbox
    assert message.to == ['tester@example.test'] and message.subject.startswith(f"[For {people['manager'].email}]")
    assert 'medical' not in message.body


def test_copied_people_get_no_buttons(people):  # noqa: F811
    """The approver's email has Accept and Reject, so copied people get their own."""
    request_id = ask(people, cc_employee_ids=[people['ids']['other']])
    approvals.approve_leave_request(people['manager'], request_id=request_id)
    emails = fetch_all("SELECT to_email,cc_emails::text AS cc FROM email_outbox WHERE channel='email'")
    # One about the request and one about the answer. The applicant's has unpaid days in it, so nobody is copied on it.
    assert sorted(row['to_email'].split('@')[0] for row in emails) == ['employee', 'manager', 'other', 'other']
    assert {row['cc'] for row in emails} == {'[]'}


def test_migration_stops_while_a_birthday_request_waits(people, born, day):  # noqa: F811
    execute((SCHEMA / '0036_midday_starts_and_ends_down.sql').read_text(encoding='utf-8'), None)
    execute((SCHEMA / '0021_wedding_anniversary_down.sql').read_text(encoding='utf-8'), None)
    execute((SCHEMA / '0018_half_days_and_documents_down.sql').read_text(encoding='utf-8'), None)
    execute((SCHEMA / '0014_birthday_credit_down.sql').read_text(encoding='utf-8'), None)
    execute("""INSERT INTO leave_requests (employee_id,leave_type,from_day,to_day,days,reason,approver_id)
        VALUES (%s,'birthday',%s,%s,1,'x',%s)""", (people['ids']['employee'], day, day, people['ids']['manager']))
    up = (SCHEMA / '0014_birthday_credit.sql').read_text(encoding='utf-8')
    with pytest.raises(DatabaseError, match='waiting birthday requests'), transaction.atomic():
        execute(up, None)
    execute("UPDATE leave_requests SET status='cancelled'")
    execute(up, None)


@pytest.mark.parametrize('year,born_on,expected', [
    (2027, date(1996, 2, 29), date(2027, 2, 28)), (2028, date(1996, 2, 29), date(2028, 2, 29)),
    (2027, date(1996, 12, 31), date(2027, 12, 31)),
])
def test_birthday_in_a_year(year, born_on, expected):
    assert date_in_year(year, born_on) == expected


def test_first_day_back_skips_weekends_holidays_and_following_leave():
    friday, monday = date(2027, 1, 8), date(2027, 1, 11)
    assert first_day_back(friday, [(friday, friday)], []) == monday
    assert first_day_back(friday, [(friday, friday), (monday, monday)], [date(2027, 1, 12)]) == date(2027, 1, 13)


def test_missing_employee_has_no_leave_numbers(people):  # noqa: F811
    with pytest.raises(RuntimeError):
        settings_queries.get_employee_leave_settings(people['hr'].id)

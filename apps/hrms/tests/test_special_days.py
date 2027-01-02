"""Birthday or anniversary leave: one day a year, taken on the date itself, without approval and outside the balance."""
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.db import DatabaseError, IntegrityError, transaction

from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.db.rls import rls_context
from apps.common.tests.test_database_roles import become  # noqa: F401
from apps.hrms.services import holidays, ledger, requests, special_days
from apps.hrms.services.leave_rules import today_ist
from apps.people.services import employees as people_service
from .test_protections import API, admin, browser, people, refused, send  # noqa: F401

pytestmark = pytest.mark.django_db
YEAR = today_ist().year
# The tests run as if the year had just begun, so that the dates below are still to come.
NEW_YEAR = date(YEAR, 1, 1)


def weekday(month, number, day=10):
    """The first such weekday (0 is Monday) from this day of the month on."""
    first = date(YEAR, month, day)
    return first + timedelta(days=(number - first.weekday()) % 7)


WEDNESDAY, THURSDAY, SATURDAY = weekday(6, 2), weekday(8, 3), weekday(9, 5)


@pytest.fixture(autouse=True)
def new_year(people, monkeypatch):  # noqa: F811
    execute('UPDATE employees SET joined_on=%s', (date(YEAR - 1, 1, 1),))

    def set_day(day):
        for module in (special_days, requests):
            monkeypatch.setattr(module, 'today_ist', lambda: day)
    set_day(NEW_YEAR)
    return set_day


def dates(people, admin, born=None, wed=None, person='employee'):  # noqa: F811
    people_service.patch_employee(admin, people['ids'][person], {
        'date_of_birth': born and born.replace(year=1990), 'wedding_date': wed and wed.replace(year=2015)})


def find(people, day, person='employee'):  # noqa: F811
    found = special_days.find_own_day(people[person], day)
    return found['leave_type'], found['status']


def take(people, day, person='employee'):  # noqa: F811
    return special_days.take_own_day(people[person], day=day)


def given(people, person='employee'):  # noqa: F811
    return [(row['leave_type'], row['from_day']) for row in fetch_all(
        "SELECT leave_type,from_day FROM leave_requests WHERE employee_id=%s AND status='approved' AND leave_type<>'leave' ORDER BY from_day",
        (people['ids'][person],))]


def on_leave(people, day):  # noqa: F811
    return fetch_one("""INSERT INTO leave_requests (employee_id,from_day,to_day,days,reason,approver_id)
        VALUES (%s,%s,%s,1,'Private reason',%s) RETURNING id""",
                     (people['ids']['employee'], day, day, people['ids']['manager']))['id']


def test_taking_the_day_needs_nobody_and_leaves_the_balance_alone(people, admin):  # noqa: F811
    dates(people, admin, WEDNESDAY, THURSDAY)
    before = ledger.get_balance_summary(people['employee'])['available_balance']
    assert find(people, WEDNESDAY) == ('birthday', 'available')
    assert find(people, WEDNESDAY + timedelta(days=1)) == (None, 'none')
    taken = take(people, WEDNESDAY)
    assert (taken['leave_type'], taken['status'], taken['approver_id'], taken['days']) == ('birthday', 'approved', None, 1)
    after = ledger.get_balance_summary(people['employee'])
    assert after['available_balance'] == before == Decimal(10)
    assert after['birthday_leave'] == {'status': 'credited', 'day': WEDNESDAY}
    assert after['anniversary_leave'] == {'status': 'other_taken', 'day': THURSDAY}
    assert fetch_all('SELECT id FROM leave_entries WHERE request_id IS NOT NULL') == []
    # No approval, so nothing is sent to anyone.
    assert fetch_all('SELECT id FROM notifications') == [] == fetch_all('SELECT id FROM email_outbox')
    event = fetch_one("SELECT new_value::text AS v FROM audit_events WHERE action='leave_request.birthday_taken'")['v']
    assert str(WEDNESDAY) not in event and '1990' not in event


def test_one_day_a_year_for_either_of_the_two(people, admin):  # noqa: F811
    dates(people, admin, WEDNESDAY, THURSDAY)
    take(people, THURSDAY)  # They choose which.
    assert find(people, WEDNESDAY) == ('birthday', 'used')
    assert special_days.find_own_day(people['employee'], WEDNESDAY)['used_on'] == THURSDAY
    refused(409, take, people, WEDNESDAY)
    refused(409, special_days.credit_special_day, people['hr'], employee_id=people['ids']['employee'])
    assert given(people) == [('anniversary', THURSDAY)]


def test_next_year_has_its_own_day(people, admin, new_year):  # noqa: F811
    dates(people, admin, WEDNESDAY)
    take(people, WEDNESDAY)
    later = date(YEAR + 1, WEDNESDAY.month, WEDNESDAY.day)
    if later.weekday() >= 5:
        pytest.skip('A weekend that year')
    new_year(date(YEAR + 1, 1, 1))
    assert find(people, later) == ('birthday', 'available')


def test_not_on_a_weekend_holiday_or_day_with_leave(people, admin):  # noqa: F811
    execute("INSERT INTO holidays (day,name) VALUES (%s,'Festival')", (WEDNESDAY,))
    dates(people, admin, WEDNESDAY, SATURDAY)
    assert find(people, WEDNESDAY) == ('birthday', 'day_off') and find(people, SATURDAY) == ('anniversary', 'day_off')
    refused(422, take, people, SATURDAY)
    dates(people, admin, THURSDAY)
    leave = on_leave(people, THURSDAY)
    assert find(people, THURSDAY) == ('birthday', 'has_leave')
    refused(409, take, people, THURSDAY)
    execute("UPDATE leave_requests SET status='cancelled' WHERE id=%s", (leave,))
    assert take(people, THURSDAY)['from_day'] == THURSDAY


def test_both_on_one_date_and_the_first_anniversary(people, admin):  # noqa: F811
    dates(people, admin, WEDNESDAY, WEDNESDAY)
    assert find(people, WEDNESDAY) == ('birthday', 'available')
    # Written directly, because the profile refuses a wedding that is still to come when the test runs early in the year.
    from apps.people.queries import employees
    record = employees.get_record(people['ids']['employee'])
    employees.update(people['ids']['employee'], {**record, 'date_of_birth': None, 'wedding_date': THURSDAY})
    assert find(people, THURSDAY) == (None, 'none')  # The first anniversary is a year after the wedding.


def test_a_day_too_long_ago_is_closed(people, admin, new_year):  # noqa: F811
    dates(people, admin, WEDNESDAY)
    new_year(WEDNESDAY + timedelta(days=8))
    assert find(people, WEDNESDAY) == ('birthday', 'closed')
    new_year(WEDNESDAY + timedelta(days=7))
    assert find(people, WEDNESDAY) == ('birthday', 'available')


def test_they_give_it_back_only_before_it_comes(people, admin, new_year):  # noqa: F811
    dates(people, admin, WEDNESDAY, THURSDAY)
    leave = take(people, WEDNESDAY)['id']
    new_year(WEDNESDAY)
    refused(403, requests.cancel_leave_request, people['employee'], request_id=leave)
    new_year(NEW_YEAR)
    requests.cancel_leave_request(people['employee'], request_id=leave)
    assert given(people) == [] and fetch_all('SELECT id FROM email_outbox') == []
    assert take(people, THURSDAY)['leave_type'] == 'anniversary'  # The day of the year is free again.
    requests.cancel_leave_request(people['hr'], request_id=fetch_one(
        "SELECT id FROM leave_requests WHERE status='approved'")['id'])


def test_one_given_by_someone_else_is_not_theirs_to_give_back(people, admin):  # noqa: F811
    dates(people, admin, WEDNESDAY)
    leave = special_days.credit_special_day(people['hr'], employee_id=people['ids']['employee'])['id']
    refused(403, requests.cancel_leave_request, people['employee'], request_id=leave)
    refused(403, special_days.credit_special_day, people['hr'], employee_id=people['ids']['hr'])


def test_who_sees_that_someone_is_off_for_it(people, admin):  # noqa: F811
    dates(people, admin, wed=THURSDAY)
    url = f'{API}leave/calendar?from_day={THURSDAY}&to_day={THURSDAY}'

    def shown(person):
        response = browser(people[person]).get(url)
        assert '2015' not in response.content.decode()
        return [(row['leave_type'], row['on_leave']) for row in response.json()['birthdays']]
    assert shown('employee') == shown('manager') == [('anniversary', False)]
    take(people, THURSDAY)
    assert shown('employee') == shown('manager') == shown('hr') == [('anniversary', True)]
    assert all(off is False for _, off in shown('other'))


def test_through_the_api(people, admin):  # noqa: F811
    dates(people, admin, wed=THURSDAY)
    client = browser(people['employee'])
    assert client.get(f'{API}leave/own-day?day={THURSDAY}').json() == {
        'leave_type': 'anniversary', 'status': 'available', 'used_on': None}
    created = send(people['employee'], 'leave/own-day', day=THURSDAY)
    assert (created.status_code, created.json()['leave_type'], created.json()['status']) == (201, 'anniversary', 'approved')
    assert send(people['employee'], 'leave/own-day', day=THURSDAY).status_code == 409
    assert send(people['employee'], 'leave/own-day', day=WEDNESDAY).status_code == 422
    assert client.get(API + 'leave/requests').json() == []
    kept, = client.get(API + 'leave/requests?leave_type=anniversary').json()
    assert kept['from_day'] == str(THURSDAY)
    assert browser(people['hr']).get(API + 'leave/approvals?status=approved').json() == []


def test_it_works_with_the_restricted_database_role(people, admin, become):  # noqa: F811
    dates(people, admin, WEDNESDAY)
    become('pravi_app')
    with rls_context(people['employee'].id):
        leave = take(people, WEDNESDAY)
        requests.cancel_leave_request(people['employee'], request_id=leave['id'])
    insert = """INSERT INTO leave_requests (employee_id,leave_type,from_day,to_day,days,reason,status,decided_by,decided_at)
        VALUES (%s,'birthday',%s,%s,1,'x','approved',%s,now())"""
    with rls_context(people['employee'].id), pytest.raises(DatabaseError), transaction.atomic():
        execute(insert, (people['ids']['other'], WEDNESDAY, WEDNESDAY, people['employee'].id))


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


def test_new_holiday_does_not_move_a_taken_day(people, admin):  # noqa: F811
    dates(people, admin, wed=THURSDAY)
    take(people, THURSDAY)
    holidays.create_holiday(people['hr'], day=THURSDAY, name='Festival')
    assert given(people) == [('anniversary', THURSDAY)]


def test_dashboard_shows_everyone_the_coming_days_without_the_year(people, admin, new_year):  # noqa: F811
    today = today_ist()
    new_year(today)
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

"""Rules that stop people changing their own balance, reading private reasons or keeping access after leaving."""
from datetime import date, timedelta
from decimal import Decimal
import json

import pytest
from django.test import Client
from ninja.errors import HttpError

from apps.common import permissions as P
from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.tests.test_authentication import login_session
from apps.hrms.services import accrual, approvals, escalation, ledger, requests, withdrawals
from apps.hrms.services.leave_rules import today_ist
from apps.people.services import employees as people_service
from apps.people.services import organization
from .test_phase3_db import _make_employee, _make_user, _next_weekday

pytestmark = pytest.mark.django_db
API = '/api/v1/hrms/'
GRANT = "INSERT INTO user_permissions (user_id,permission_id,granted_by) SELECT %s,id,%s FROM permissions WHERE key=%s"


@pytest.fixture
def people(settings):
    settings.GOOGLE_ALLOWED_DOMAINS = ('example.test',)
    team = {name: _make_user(email=f'{name}@example.test', name=name, role='hr' if name == 'hr' else 'employee',
                             grant_leave_manage=name == 'hr') for name in ('hr', 'manager', 'new_manager', 'employee', 'other')}
    for user in team.values():
        execute('INSERT INTO google_identities (user_id,subject,hosted_domain) VALUES (%s,%s,%s)',
                (user.id, str(user.id), 'example.test'))
    ids = {name: _make_employee(user.id) for name, user in team.items()}
    execute('UPDATE employees SET manager_id=%s WHERE id=%s', (ids['manager'], ids['employee']))
    ledger.create_correction(team['hr'], employee_id=ids['employee'], days=Decimal(10), note='Opening')
    execute('DELETE FROM email_outbox')  # The message about the opening balance.
    execute('DELETE FROM notifications')
    return {**team, 'ids': ids}


@pytest.fixture
def admin():
    owner = _make_user(email='owner@example.test', name='Owner', role='super_admin')
    powers = P.expand({'people.manage', 'departments.manage'})
    for key in powers:
        execute(GRANT, (owner.id, owner.id, key))
    return owner.__class__(owner.id, owner.email, owner.name, owner.role, frozenset(powers))


def browser(user):
    client = Client()
    login_session(client, user.id)
    session = client.session
    session['authenticated_email'] = user.email
    session.save()
    return client


def send(user, path, **values):
    return browser(user).post(API + path, data=json.dumps(values, default=str), content_type='application/json')


def ask(people, person='employee', offset=14, days=1, **changes):
    start = _next_weekday(today_ist() + timedelta(days=offset))
    return requests.submit_leave_request(people[person], from_day=start, to_day=start + timedelta(days=days - 1),
                                         reason='Private medical reason', **changes)['id']


def withdraw(people, request_id, person='employee', by='manager'):
    """Withdraw approved leave as people do: the applicant asks and the approver agrees."""
    waiting = withdrawals.ask_to_withdraw(people[person], request_id=request_id, reason='Private change of plans')
    return withdrawals.approve_withdrawal(people[by], withdrawal_id=waiting['withdrawal']['id'])


def approver(request_id):
    return fetch_one('SELECT approver_id FROM leave_requests WHERE id=%s', (request_id,))['approver_id']


def refused(status, action, *args, **kwargs):
    with pytest.raises(HttpError) as error:
        action(*args, **kwargs)
    assert error.value.status_code == status


# Balances

def test_leave_manager_cannot_change_their_own_balance(people):
    refused(403, ledger.create_correction, people['hr'], employee_id=people['ids']['hr'], days=Decimal(5), note='Extra')
    assert send(people['hr'], 'leave/ledger/corrections', employee_id=people['ids']['hr'], days=5, note='x').status_code == 403


@pytest.mark.parametrize('days', [10 ** 8, -61, '0.001', 'NaN'])
def test_correction_amount_is_limited(people, days):
    response = send(people['hr'], 'leave/ledger/corrections', employee_id=people['ids']['employee'], days=days, note='x')
    assert response.status_code == 422


def test_correction_cannot_name_another_persons_request(people):
    request_id = ask(people)
    refused(400, ledger.create_correction, people['hr'], employee_id=people['ids']['other'], days=Decimal(1), note='x',
            request_id=request_id)


def test_leave_manager_cannot_take_back_their_own_past_leave(people):
    ledger_id = people['ids']['hr']
    execute("INSERT INTO leave_entries (employee_id,days,kind,note,created_by) VALUES (%s,5,'correction','x',%s)",
            (ledger_id, people['other'].id))
    today = today_ist()
    row = fetch_one("""INSERT INTO leave_requests (employee_id,from_day,to_day,days,reason,status,approver_id,decided_by,decided_at)
        VALUES (%s,%s,%s,1,'x','approved',%s,%s,now()) RETURNING id""",
        (ledger_id, today, today, people['ids']['manager'], people['manager'].id))
    refused(403, requests.cancel_leave_request, people['hr'], request_id=row['id'])


def test_cancelled_leave_is_refunded_even_after_a_linked_correction(people):
    request_id = ask(people)
    approvals.approve_leave_request(people['manager'], request_id=request_id)
    ledger.create_correction(people['hr'], employee_id=people['ids']['employee'], days=Decimal(1), note='x', request_id=request_id)
    withdraw(people, request_id)
    summary = ledger.get_balance_summary(people['employee'])
    assert (summary['available_balance'], summary['total_taken']) == (Decimal(11), Decimal(0))
    assert summary['total_corrections'] == Decimal(11)  # The opening balance and the linked correction, not the refund.
    refund = fetch_all('SELECT days FROM leave_entries WHERE reversal_of=%s', (request_id,))
    assert [row['days'] for row in refund] == [Decimal(1)]


def test_credits_only_for_started_quarters_and_closed_years(people):
    today = date(2027, 4, 1)
    refused(400, accrual.run_leave_credit, people['hr'], period='2027-Q3', today=today)
    refused(400, accrual.run_leave_credit, people['hr'], period='2025-Q4', today=today)
    refused(400, accrual.run_year_end_expiry, people['hr'], year=2027, today=today)
    assert accrual.run_leave_credit(people['hr'], period='2027-Q2', today=today).created_entries == 5
    # The scheduler repeats a missed credit later the same day; catching up after a long outage still works.
    assert accrual.run_leave_credit(people['hr'], period='2026-Q3', today=today).created_entries == 5


# Reading requests

def test_copied_people_see_the_reason_but_nothing_else_private(people):
    request_id = ask(people, cc_employee_ids=[people['ids']['other']])
    approvals.approve_leave_request(people['manager'], request_id=request_id, decision_note='Private note')
    copied = browser(people['other']).get(f'{API}leave/requests/{request_id}')
    assert copied.status_code == 200
    shown = copied.json()
    assert shown['reason'] == 'Private medical reason'
    assert (shown['decision_note'], shown['history'], shown['documents'], shown['leave_type_name'], shown['unpaid_days']) == (None, [], [], None, None)
    assert 'Private note' not in copied.content.decode()
    # Reading it on the page, never in an email or a message.
    sent = fetch_all('SELECT subject, body, data::text AS data FROM email_outbox')
    assert sent and not any('Private medical' in str(value) for row in sent for value in row.values())
    for name in ('employee', 'manager', 'hr'):
        full = browser(people[name]).get(f'{API}leave/requests/{request_id}').json()
        assert full['reason'] == 'Private medical reason' and len(full['history']) == 2
        assert full['history'][-1]['new_value']['status'] == 'approved'
    assert browser(people['manager']).get(f'{API}leave/approvals/{request_id}').status_code == 200
    for path in ('requests', 'approvals'):
        assert browser(people['new_manager']).get(f'{API}leave/{path}/{request_id}').status_code == 403


def test_ordinary_staff_cannot_use_leave_administration(people):
    client, employee_id = people['employee'], people['ids']['other']
    for path, values in (('leave/ledger/corrections', {'employee_id': employee_id, 'days': 1, 'note': 'x'}),
                         ('leave/jobs/credits', {'period': '2026-Q1'}),
                         ('holidays', {'day': '2027-01-26', 'name': 'x'})):
        assert send(client, path, **values).status_code == 403, path
    assert browser(client).get(f'{API}leave/ledger?employee_id={employee_id}').status_code == 403
    request_id = ask(people)
    assert send(people['other'], f'leave/approvals/{request_id}/approve').status_code == 403
    assert send(people['other'], f'leave/requests/{request_id}/cancel').status_code == 403


# Malformed input

@pytest.mark.parametrize('path', [
    'holidays?year=0', 'leave/ledger?year=-5', 'leave/ledger?offset=' + '9' * 30, 'leave/requests?offset=-1',
    'leave/calendar?from_day=0001-01-01&to_day=9999-12-31', 'notifications?offset=' + '9' * 30,
])
def test_out_of_range_queries_are_rejected(people, path):
    assert browser(people['hr']).get(API + path).status_code == 422


@pytest.mark.parametrize('changes', [
    {'reason': 'a\0b'}, {'reason': 'x' * 1001}, {'to_day': '9999-12-31'},
    {'cc_employee_ids': ['00000000-0000-0000-0000-%012d' % n for n in range(11)]},
])
def test_malformed_requests_are_rejected(people, changes):
    day = _next_weekday(today_ist() + timedelta(days=14))
    values = {'from_day': day, 'to_day': day, 'reason': 'x', **changes}
    assert send(people['employee'], 'leave/requests', **values).status_code == 422


def test_very_long_ranges_are_rejected(people):
    day = today_ist() + timedelta(days=1)
    values = {'from_day': day, 'to_day': day + timedelta(days=367)}
    assert send(people['employee'], 'leave/calculate-days', **values).status_code == 400
    assert send(people['employee'], 'leave/requests', **values, reason='x').status_code == 400


# People who leave or change manager

@pytest.mark.parametrize('days,status', [(-1, 401), (0, 200), (30, 200)])
def test_access_ends_after_the_last_working_day(people, days, status):
    client = browser(people['manager'])
    execute('UPDATE employees SET left_on=%s WHERE id=%s', (today_ist() + timedelta(days=days), people['ids']['manager']))
    assert client.get(API + 'leave/approvals').status_code == status


def test_pending_requests_follow_the_new_manager(people, admin):
    pending = ask(people)
    decided = ask(people, offset=30)
    approvals.approve_leave_request(people['manager'], request_id=decided)
    people_service.patch_employee(admin, people['ids']['employee'], {'manager_id': people['ids']['new_manager']})
    assert approver(pending) == people['ids']['new_manager']
    assert approver(decided) == people['ids']['manager']  # Decided requests keep who decided them.
    refused(403, approvals.approve_leave_request, people['manager'], request_id=pending)
    assert [row['id'] for row in approvals.list_approval_queue(people['new_manager'])] == [pending]
    event = fetch_one("SELECT * FROM audit_events WHERE action='leave_request.reassigned'")
    assert event['actor_id'] == admin.id and 'Private' not in event['new_value']
    alert = fetch_all("SELECT to_email,body FROM email_outbox WHERE dedupe_key LIKE %s", (f'leave:{pending}:reassigned:%',))
    assert {row['to_email'] for row in alert} == {'new_manager@example.test'} and 'Private' not in str(alert)
    approvals.approve_leave_request(people['new_manager'], request_id=pending)


def test_other_profile_changes_do_not_move_requests(people, admin):
    pending = ask(people)
    people_service.patch_employee(admin, people['ids']['employee'], {'job_title': 'Lead'})
    assert approver(pending) == people['ids']['manager']
    assert fetch_one("SELECT COUNT(*) AS n FROM audit_events WHERE action='leave_request.reassigned'")['n'] == 0


def test_requests_follow_a_new_department_head(people, admin):
    department = organization.create_department(admin, {'name': 'Research', 'head_id': people['ids']['manager']})['id']
    # A team from before every team needed a manager.
    team = fetch_one("INSERT INTO teams (name, department_id) VALUES ('Lab', %s) RETURNING id", (department,))['id']
    execute('UPDATE employees SET manager_id=NULL,team_id=%s WHERE id=%s', (team, people['ids']['employee']))
    pending = ask(people)
    assert approver(pending) == people['ids']['manager']
    organization.patch_department(admin, department, {'head_id': people['ids']['new_manager']})
    assert approver(pending) == people['ids']['new_manager']


def test_removing_the_manager_sends_the_request_to_a_leave_manager_only_once(people, admin):
    pending = ask(people)
    people_service.patch_employee(admin, people['ids']['employee'], {'manager_id': None})
    assert approver(pending) == people['ids']['hr']
    assert fetch_one('SELECT escalated_at FROM leave_requests WHERE id=%s', (pending,))['escalated_at']
    escalation.run_escalation_sweep(actor=people['hr'])
    assert fetch_one("SELECT COUNT(*) AS n FROM audit_events WHERE action='leave_request.reassigned'")['n'] == 1


def test_escalation_repairs_requests_left_with_an_earlier_manager(people):
    pending = ask(people)
    execute('UPDATE employees SET manager_id=%s WHERE id=%s', (people['ids']['new_manager'], people['ids']['employee']))
    escalation.run_escalation_sweep(actor=people['hr'])
    assert approver(pending) == people['ids']['new_manager']

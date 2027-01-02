"""Days that the balance does not cover are unpaid everywhere, and an approver can approve only part of a request."""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import DatabaseError, connection, transaction
from django.db.migrations.loader import MigrationLoader

from apps.common import permissions as P
from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.db.rls import rls_context
from apps.common.services.actors import current_actor
from apps.common.tests.test_database_roles import become  # noqa: F401
from apps.hrms.services import approvals, calendar, ledger, requests, withdrawals
from apps.hrms.services.leave_rules import today_ist
from .test_phase3_db import _make_employee, _make_user
from .test_protections import API, GRANT, ask, browser, people, refused, send, withdraw  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def monday():
    day = today_ist() + timedelta(days=14)
    return day + timedelta(days=-day.weekday() % 7)


def want(people, start, days, accept=0, person='employee', **values):  # noqa: F811
    return requests.submit_leave_request(
        people[person], from_day=start, to_day=start + timedelta(days=days - 1), reason='Private medical reason',
        accept_unpaid=Decimal(accept), **values)['id']


def one_after_another(*asked):
    """Sends requests at different times. A test is one transaction, so without this they all have the same time."""
    sent = []
    for ask_for in asked:
        execute("UPDATE leave_requests SET requested_at = requested_at - interval '1 minute'")
        sent.append(ask_for())
    return sent


def unpaid(request_id):
    return fetch_one('SELECT unpaid_days FROM leave_requests WHERE id=%s', (request_id,))['unpaid_days']


def balance(people):  # noqa: F811
    summary = ledger.get_balance_summary(people['employee'])
    return tuple(int(summary[field]) for field in ('available_balance', 'pending_days', 'remaining_after_pending', 'unpaid_days'))


def correct(people, days):  # noqa: F811
    ledger.create_correction(people['hr'], employee_id=people['ids']['employee'], days=Decimal(days), note='x')


def mail_to(name, event):
    return [row['text'] for row in fetch_all(
        """SELECT subject || body || data::text AS text FROM email_outbox
        WHERE channel='email' AND to_email=%s AND data->>'event'=%s""", (f'{name}@example.test', event))]


def test_the_applicant_agrees_to_unpaid_days_first(people, monday):  # noqa: F811
    correct(people, -7)  # Three days left.
    values = {'from_day': monday, 'to_day': monday + timedelta(days=4)}
    assert browser(people['employee']).post(API + 'leave/calculate-days', data={k: str(v) for k, v in values.items()},
                                            content_type='application/json').json()['unpaid_days'] == '2.00'
    answer = send(people['employee'], 'leave/requests', reason='x', **values)
    assert answer.status_code == 422 and '2 of these 5 days would be unpaid' in answer.json()['detail']
    assert send(people['employee'], 'leave/requests', reason='x', accept_unpaid=1, **values).status_code == 422
    sent = send(people['employee'], 'leave/requests', reason='x', accept_unpaid=2, **values)
    assert (sent.status_code, sent.json()['days'], sent.json()['unpaid_days']) == (201, '5.00', '2.00')
    assert balance(people) == (3, 5, 0, 0)


def test_only_paid_days_leave_the_balance_and_come_back(people, monday):  # noqa: F811
    correct(people, -7)
    request_id = want(people, monday, 5, accept=2)
    approvals.approve_leave_request(people['manager'], request_id=request_id)
    assert balance(people) == (0, 0, 0, 2)
    assert fetch_one("SELECT days FROM leave_entries WHERE kind='leave_taken'")['days'] == -3
    withdraw(people, request_id)
    assert balance(people) == (3, 0, 3, 0)


def test_leave_without_any_balance_is_all_unpaid(people, monday):  # noqa: F811
    correct(people, -10)
    request_id = want(people, monday, 2, accept=2)
    approvals.approve_leave_request(people['manager'], request_id=request_id)
    assert not fetch_all("SELECT id FROM leave_entries WHERE kind='leave_taken'") and balance(people) == (0, 0, 0, 2)
    withdraw(people, request_id)
    assert balance(people) == (0, 0, 0, 0) and not fetch_all('SELECT id FROM leave_entries WHERE reversal_of IS NOT NULL')


def test_unpaid_days_follow_every_change_of_the_balance(people, monday):  # noqa: F811
    first, second, third = one_after_another(
        lambda: want(people, monday, 4), lambda: want(people, monday + timedelta(days=7), 5),
        lambda: want(people, monday + timedelta(days=14), 3, accept=2))
    assert [unpaid(r) for r in (first, second, third)] == [0, 0, 2]
    correct(people, -3)  # 7 left for 12.
    assert [unpaid(r) for r in (first, second, third)] == [0, 2, 3]
    approvals.approve_leave_request(people['manager'], request_id=second)  # The order of approval changes nothing.
    assert [unpaid(r) for r in (first, second, third)] == [0, 2, 3]
    correct(people, 2)
    assert [unpaid(r) for r in (first, second, third)] == [0, 2, 1]  # Decided leave stays as it was decided.
    approvals.reject_leave_request(people['manager'], request_id=first, decision_note='No')
    assert unpaid(third) == 0
    requests.cancel_leave_request(people['employee'], request_id=third)
    assert balance(people) == (6, 0, 6, 2)


def test_who_reads_about_unpaid_days(people, monday):  # noqa: F811
    correct(people, -10)
    request_id = want(people, monday, 5, accept=5, cc_employee_ids=[people['ids']['other']])
    approvals.approve_leave_request(people['manager'], request_id=request_id)
    for name, event in (('manager', 'submitted'), ('employee', 'approved')):
        text, = mail_to(name, event)
        assert 'All of it is unpaid' in text and 'Of these unpaid' in text
    for event in ('submitted', 'approved'):
        text, = mail_to('other', event)
        assert 'unpaid' not in text.lower()
    assert requests.get_request_detail(people['other'], request_id=request_id)['unpaid_days'] is None
    row, = [row for row in ledger.list_balances(people['hr']) if row['employee_id'] == people['ids']['employee']]
    assert row['unpaid_days'] == 5
    month = calendar.get_calendar_feed(people['manager'], from_day=monday, to_day=monday)
    assert [leave['unpaid_days'] for leave in month['leaves']] == [5]


def approve(people, request_id, person='manager', **values):  # noqa: F811
    return send(people[person], f'leave/approvals/{request_id}/approve', **values)


def test_part_of_a_request_can_be_approved(people, monday):  # noqa: F811
    request_id = want(people, monday, 5, cc_employee_ids=[people['ids']['other']])
    part = {'from_day': monday, 'to_day': monday + timedelta(days=2)}
    shown = send(people['manager'], f'leave/approvals/{request_id}/calculate-part', **part).json()
    assert shown == {'working_days': '3.00', 'unpaid_days': '0.00'}
    assert approve(people, request_id, **part).status_code == 400  # The reason is missing.
    done = approve(people, request_id, decision_note='Private: the audit is on Thursday', **part).json()
    assert (done['status'], done['days'], done['to_day'], done['asked_days'], done['asked_to_day']) == (
        'approved', '3.00', str(part['to_day']), '5.00', str(monday + timedelta(days=4)))
    assert balance(people) == (7, 0, 7, 0)
    text, = mail_to('employee', 'approved')
    assert 'approved in part' in text and 'Asked for' in text and 'Private' not in text
    own = browser(people['employee']).get(f'{API}leave/requests/{request_id}').json()
    assert own['decision_note'] == 'Private: the audit is on Thursday'
    # The days that were refused are free again.
    want(people, monday + timedelta(days=3), 2)
    withdraw(people, request_id)
    assert balance(people) == (10, 2, 8, 0)


def test_a_part_uses_the_paid_days_first(people, monday):  # noqa: F811
    correct(people, -8)
    request_id, later = one_after_another(
        lambda: want(people, monday, 5, accept=3), lambda: want(people, monday + timedelta(days=7), 1, accept=1))
    part = {'from_day': monday + timedelta(days=4), 'to_day': monday + timedelta(days=4)}
    assert approvals.preview_part(people['manager'], request_id=request_id, **part) == {'working_days': 1, 'unpaid_days': 0}
    approvals.approve_leave_request(people['manager'], request_id=request_id, decision_note='x', **part)
    assert (unpaid(request_id), unpaid(later)) == (0, 0)  # The other request can use the day that came free.
    assert balance(people) == (1, 1, 0, 0)


@pytest.mark.parametrize(('first', 'last', 'status'), [
    (-1, 2, 400), (0, 7, 400), (3, 1, 400), (5, 6, 400), (0, 4, 400), (0, None, 400), (1, 3, 200),
])
def test_the_part_lies_inside_the_request(people, monday, first, last, status):  # noqa: F811
    request_id = want(people, monday, 7)  # Monday to Sunday, so five working days.
    values = {'from_day': monday + timedelta(days=first)}
    if last is not None:
        values['to_day'] = monday + timedelta(days=last)
    answer = approve(people, request_id, decision_note='x', **values)
    assert answer.status_code == status, answer.json()
    assert balance(people)[0] == (7 if status == 200 else 10)


def test_half_a_day_and_other_people_cannot_be_part_approved(people, monday):  # noqa: F811
    half = want(people, monday, 1, day_part='first_half')
    assert approve(people, half, decision_note='x', from_day=monday, to_day=monday + timedelta(days=1)).status_code == 400
    whole = want(people, monday + timedelta(days=7), 5)
    part = {'from_day': monday + timedelta(days=7), 'to_day': monday + timedelta(days=8)}
    for name in ('employee', 'other', 'hr'):
        assert approve(people, whole, name, decision_note='x', **part).status_code == 403
    assert send(people['other'], f'leave/approvals/{whole}/calculate-part', **part).status_code == 403


def test_it_all_works_with_the_restricted_database_role(people, monday, become):  # noqa: F811
    correct(people, -8)
    become('pravi_app')
    with rls_context(people['employee'].id):
        request_id = want(people, monday, 5, accept=3)
        with pytest.raises(DatabaseError, match='Someone else must decide'), transaction.atomic():
            execute('UPDATE leave_requests SET days=1, unpaid_days=0')
    with rls_context(people['manager'].id):
        approvals.approve_leave_request(people['manager'], request_id=request_id, decision_note='x',
                                        from_day=monday, to_day=monday + timedelta(days=3))
    with rls_context(people['employee'].id):
        assert balance(people) == (0, 0, 0, 2)
        with pytest.raises(DatabaseError, match='Someone else must decide'), transaction.atomic():
            execute('UPDATE leave_requests SET unpaid_days=0')
        waiting = withdrawals.ask_to_withdraw(people['employee'], request_id=request_id, reason='x')['withdrawal']['id']
    with rls_context(people['manager'].id):
        withdrawals.approve_withdrawal(people['manager'], withdrawal_id=waiting)
    with rls_context(people['employee'].id):
        assert balance(people) == (2, 0, 2, 0)
        # HR changes a balance without seeing requests, and what waits is still counted again.
        request_id = want(people, monday, 5, accept=3)
    execute('RESET ROLE')
    execute("DELETE FROM user_permissions WHERE user_id=%s AND permission_id IN (SELECT id FROM permissions WHERE key IN ('leave.requests','leave.approve','leave_requests.read','leave_approvals.update'))", (people['hr'].id,))
    become('pravi_app')
    with rls_context(people['hr'].id):
        ledger.create_correction(current_actor(people['hr']), employee_id=people['ids']['employee'], days=Decimal(2), note='x')
    execute('RESET ROLE')
    assert unpaid(request_id) == 1


# A super admin needs no approval

@pytest.fixture
def owner(people):  # noqa: F811
    def make(name, days=10):
        user = _make_user(email=f'{name}@example.test', name=name, role='super_admin')
        for key in P.expand({'leave.manage', 'leave.requests', 'leave.approve'}):
            execute(GRANT, (user.id, user.id, key))
        people[name], people['ids'][name] = current_actor(user), _make_employee(user.id)
        execute('INSERT INTO google_identities (user_id,subject,hosted_domain) VALUES (%s,%s,%s)', (user.id, str(user.id), 'example.test'))
        ledger.create_correction(people['hr'], employee_id=people['ids'][name], days=Decimal(days), note='x')
        execute('DELETE FROM notifications')
        execute('DELETE FROM email_outbox')
        return people[name]
    return make


def balance_of(people, name):  # noqa: F811
    summary = ledger.get_balance_summary(people[name])
    return tuple(int(summary[field]) for field in ('available_balance', 'pending_days', 'unpaid_days'))


def nobody_was_told():
    return not fetch_all('SELECT id FROM email_outbox') and not fetch_all('SELECT id FROM notifications')


def test_leave_of_a_super_admin_counts_at_once_and_nobody_is_told(people, owner, monday):  # noqa: F811
    boss = owner('boss')
    owner('partner')
    assert browser(boss).get(API + 'leave/approver').json() == {'employee_id': None, 'name': None, 'with_hr': False}
    sent = send(boss, 'leave/requests', reason='x', from_day=monday, to_day=monday + timedelta(days=2))
    assert sent.status_code == 201, sent.json()
    row = sent.json()
    assert (row['status'], row['approver_id'], row['decided_by']) == ('approved', None, str(boss.id))
    assert balance_of(people, 'boss') == (7, 0, 0) and nobody_was_told()
    own, = browser(boss).get(API + 'leave/requests').json()
    assert (own['status'], own['approver_name']) == ('approved', None)
    assert browser(people['hr']).get(f"{API}leave/requests/{row['id']}").json()['status'] == 'approved'
    for name in ('hr', 'partner', 'boss'):
        assert browser(people[name]).get(API + 'leave/approvals').json() == []
    ended = send(boss, f"leave/requests/{row['id']}/cancel")
    assert ended.status_code == 200 and ended.json()['status'] == 'cancelled'
    assert balance_of(people, 'boss') == (10, 0, 0) and nobody_was_told()
    assert send(boss, f"leave/requests/{row['id']}/cancel").status_code == 409


def test_a_super_admin_still_agrees_to_unpaid_days_and_copies_nobody(people, owner, monday):  # noqa: F811
    boss = owner('boss', days=1)
    values = {'reason': 'x', 'from_day': monday, 'to_day': monday + timedelta(days=2)}
    assert send(boss, 'leave/requests', **values).status_code == 422
    assert send(boss, 'leave/requests', accept_unpaid=2, cc_employee_ids=[str(people['ids']['other'])], **values).status_code == 400
    assert send(boss, 'leave/requests', accept_unpaid=2, **values).json()['unpaid_days'] == '2.00'
    assert balance_of(people, 'boss') == (0, 0, 2) and nobody_was_told()


def test_only_hr_takes_back_leave_that_has_started(people, owner, monday):  # noqa: F811
    boss = owner('boss')
    request_id = want(people, monday, 1, person='boss')
    refused(409, withdrawals.ask_to_withdraw, boss, request_id=request_id, reason='x')
    execute('UPDATE leave_requests SET from_day=%s WHERE id=%s', (today_ist(), request_id))
    refused(409, requests.cancel_leave_request, boss, request_id=request_id)
    assert requests.cancel_leave_request(people['hr'], request_id=request_id)['status'] == 'cancelled'
    assert balance_of(people, 'boss') == (10, 0, 0)


def test_the_database_lets_only_super_admins_approve_their_own_leave(people, owner, monday, become):  # noqa: F811
    boss = owner('boss')
    become('pravi_app')
    with rls_context(boss.id):
        request_id = want(people, monday, 2, person='boss')
        assert balance_of(people, 'boss') == (8, 0, 0)
        requests.cancel_leave_request(boss, request_id=request_id)
        assert balance_of(people, 'boss') == (10, 0, 0)
    insert = """INSERT INTO leave_requests (employee_id,from_day,to_day,days,reason,status,approver_id,decided_by,decided_at)
        VALUES (%s,%s,%s,1,'x','approved',%s,%s,now())"""
    for name, approver in (('employee', None), ('employee', 'manager'), ('hr', None)):
        with rls_context(people[name].id), pytest.raises(DatabaseError, match='row-level security'), transaction.atomic():
            execute(insert, (people['ids'][name], monday, monday, approver and people['ids'][approver], people[name].id))
    with rls_context(people['employee'].id):
        want(people, monday, 1)
        with pytest.raises(DatabaseError), transaction.atomic():
            execute('UPDATE leave_requests SET approver_id=NULL')


def test_a_request_sent_before_becoming_super_admin_is_still_decided(people, monday):  # noqa: F811
    request_id = want(people, monday, 1)
    execute("UPDATE users SET role='super_admin' WHERE id=%s", (people['employee'].id,))
    refused(403, approvals.approve_leave_request, people['employee'], request_id=request_id)
    assert approvals.approve_leave_request(people['manager'], request_id=request_id)['status'] == 'approved'


def test_undoing_the_migration_stops_while_leave_has_no_approver(people, owner, monday):  # noqa: F811
    owner('boss')
    want(people, monday, 1, person='boss')
    migration = MigrationLoader(None).disk_migrations['database_schema', '0032_super_admin_leave'].operations[0]
    with pytest.raises(DatabaseError, match='had no approver'), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(migration.reverse_sql)


def test_with_nobody_to_decide_the_message_says_what_to_do(people):  # noqa: F811
    execute('UPDATE employees SET manager_id=NULL')
    execute('DELETE FROM user_permissions')
    answer = browser(people['employee']).get(API + 'leave/approver')
    assert answer.status_code == 422 and 'give someone else the access to approve' in answer.json()['detail']

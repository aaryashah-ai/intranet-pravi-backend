"""Approved leave is withdrawn only when someone else agrees. Until then it counts, and its days return once."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Barrier

import pytest
from django.db import IntegrityError, connections, transaction
from ninja.errors import HttpError

from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.db.rls import rls_context
from apps.hrms.services import approvals, escalation, ledger, requests, withdrawals
from apps.hrms.services.leave_rules import today_ist
from apps.people.services import employees as people_service
from .test_protections import API, admin, ask, browser, people, refused, send, withdraw  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def leave(people):  # noqa: F811
    request_id = ask(people, days=1, cc_employee_ids=[people['ids']['other']])
    approvals.approve_leave_request(people['manager'], request_id=request_id)
    return request_id


def balance(people):  # noqa: F811
    return ledger.get_balance_summary(people['employee'])['available_balance']


def want(people, request_id, person='employee', reason='Private change of plans'):  # noqa: F811
    return send(people[person], f'leave/requests/{request_id}/withdrawals', reason=reason)


def decide(people, withdrawal_id, how, person='manager', **values):  # noqa: F811
    return send(people[person], f'leave/withdrawals/{withdrawal_id}/{how}', **values)


def messages(event):
    """Who was told, by channel, and whether someone was copied on it. Copied people get their own message."""
    rows = fetch_all("SELECT channel,to_email,cc_emails::text AS cc FROM email_outbox WHERE data->>'event'=%s", (event,))
    return sorted((row['channel'], row['to_email'].split('@')[0], row['cc'] != '[]') for row in rows)


def test_leave_stays_approved_until_the_approver_agrees(people, leave):  # noqa: F811
    answer = want(people, leave)
    waiting = answer.json()['withdrawal']
    assert (answer.status_code, answer.json()['status'], waiting['status']) == (201, 'approved', 'pending')
    assert balance(people) == 9
    queue = browser(people['manager']).get(API + 'leave/approvals').json()
    assert [(row['id'], row['withdrawal']['reason']) for row in queue] == [(str(leave), 'Private change of plans')]
    assert browser(people['hr']).get(API + 'leave/approvals').json() == []  # Not escalated.
    done = decide(people, waiting['id'], 'approve').json()
    assert (done['status'], done['withdrawal']['status'], done['withdrawal']['decided_by_name']) == ('cancelled', 'approved', 'manager')
    assert balance(people) == 10
    assert browser(people['manager']).get(API + 'leave/approvals').json() == []
    for how, values in (('approve', {}), ('reject', {'decision_note': 'x'})):
        assert decide(people, waiting['id'], how, **values).status_code == 409
    assert balance(people) == 10
    assert fetch_one('SELECT COUNT(*) AS n FROM leave_entries WHERE reversal_of=%s', (leave,))['n'] == 1


def test_after_a_refusal_the_leave_stands_and_the_employee_can_ask_again(people, leave):  # noqa: F811
    first = want(people, leave).json()['withdrawal']['id']
    assert want(people, leave).status_code == 409  # One at a time.
    assert decide(people, first, 'reject', decision_note=' ').status_code == 400
    refusal = decide(people, first, 'reject', decision_note='We need the handover').json()
    assert (refusal['status'], refusal['withdrawal']['status']) == ('approved', 'rejected')
    own = browser(people['employee']).get(f'{API}leave/requests/{leave}').json()
    assert own['withdrawal']['decision_note'] == 'We need the handover' and balance(people) == 9
    second = want(people, leave).json()['withdrawal']['id']
    assert second != first
    assert decide(people, first, 'approve').status_code == 409
    assert decide(people, second, 'approve').json()['status'] == 'cancelled'
    # The second request sent its own messages.
    assert messages('withdrawal_requested') == [('email', 'manager', False)] * 2 + [('slack', 'manager', False)] * 2
    portal = fetch_all("SELECT id FROM notifications WHERE user_id=%s AND kind='leave.withdrawal_requested'", (people['manager'].id,))
    assert len(portal) == 2


def test_each_message_reaches_the_right_people_without_reasons(people, leave):  # noqa: F811
    waiting = want(people, leave).json()['withdrawal']['id']
    decide(people, waiting, 'reject', decision_note='Private refusal')
    withdraw(people, leave)
    assert messages('withdrawal_rejected') == [('email', 'employee', False), ('slack', 'employee', False)]
    assert messages('withdrawal_approved') == [(channel, name, False) for channel in ('email', 'slack')
                                               for name in ('employee', 'other')]
    text = str(fetch_all('SELECT subject,body,data::text FROM email_outbox')) + str(fetch_all('SELECT title FROM notifications'))
    assert 'Private' not in text
    history = browser(people['manager']).get(f'{API}leave/requests/{leave}').json()['history']
    assert [event['action'].split('.')[1] for event in history] == [
        'submitted', 'approved', 'withdrawal_requested', 'withdrawal_rejected', 'withdrawal_requested',
        'withdrawal_approved', 'cancelled']
    assert 'Private' not in str(history)


def test_the_approver_hears_when_a_waiting_request_is_withdrawn_or_hr_takes_leave_back(people, leave):  # noqa: F811
    pending = ask(people, offset=28)
    requests.cancel_leave_request(people['employee'], request_id=pending)
    assert messages('cancelled') == [('email', 'employee', False), ('email', 'manager', False),
                                     ('slack', 'employee', False), ('slack', 'manager', False)]
    waiting = want(people, leave).json()['withdrawal']['id']
    requests.cancel_leave_request(people['hr'], request_id=leave)  # Also answers the waiting withdrawal.
    assert len(messages('cancelled')) == 10 and balance(people) == 10
    row = fetch_one('SELECT status,decided_by FROM leave_withdrawals WHERE id=%s', (waiting,))
    assert (row['status'], row['decided_by']) == ('approved', people['hr'].id)


def test_the_employee_hears_about_credited_and_removed_days_without_the_reason(people):  # noqa: F811
    execute('DELETE FROM email_outbox')
    for days in (Decimal('1.5'), Decimal(-1)):
        ledger.create_correction(people['hr'], employee_id=people['ids']['employee'], days=days, note='Private note')
    rows = fetch_all("SELECT to_email,body FROM email_outbox WHERE channel='email' ORDER BY id")
    assert {row['to_email'] for row in rows} == {people['employee'].email}
    assert {row['body'] for row in rows} == {'HR changed your leave balance: 1.5 days credited to your leave balance.',
                                             'HR changed your leave balance: 1 day removed from your leave balance.'}


def test_who_may_ask_and_decide(people, leave):  # noqa: F811
    for person in ('manager', 'hr', 'other'):
        assert want(people, leave, person).status_code == 403
    assert want(people, leave, reason='  ').status_code == 400
    assert want(people, '00000000-0000-0000-0000-000000000000').status_code == 404
    waiting = want(people, leave).json()['withdrawal']['id']
    for person in ('employee', 'other', 'new_manager', 'hr'):  # HR only once it has moved to HR.
        assert decide(people, waiting, 'approve', person).status_code == 403
        assert decide(people, waiting, 'reject', person, decision_note='x').status_code == 403
    # Someone who was only copied sees the leave, not the withdrawal.
    assert browser(people['other']).get(f'{API}leave/requests/{leave}').json()['withdrawal'] is None
    assert send(people['employee'], f'leave/requests/{leave}/cancel').status_code == 403


def test_leave_managers_need_someone_else_for_their_own_leave(people):  # noqa: F811
    execute('UPDATE employees SET manager_id=%s WHERE id=%s', (people['ids']['manager'], people['ids']['hr']))
    ledger.create_correction(people['hr'], employee_id=people['ids']['manager'], days=Decimal(1), note='x')
    execute("INSERT INTO leave_entries (employee_id,days,kind,note,created_by) VALUES (%s,5,'correction','x',%s)",
            (people['ids']['hr'], people['manager'].id))
    own = ask(people, 'hr')
    approvals.approve_leave_request(people['manager'], request_id=own)
    refused(403, requests.cancel_leave_request, people['hr'], request_id=own)
    waiting = withdrawals.ask_to_withdraw(people['hr'], request_id=own, reason='x')['withdrawal']['id']
    execute('UPDATE leave_withdrawals SET escalated_at=now()')  # Now anyone in HR may decide, except them.
    refused(403, withdrawals.approve_withdrawal, people['hr'], withdrawal_id=waiting)
    assert withdrawals.approve_withdrawal(people['manager'], withdrawal_id=waiting)['status'] == 'cancelled'


def test_leave_that_started_needs_hr_but_a_waiting_withdrawal_can_still_be_decided(people, leave):  # noqa: F811
    waiting = want(people, leave).json()['withdrawal']['id']
    second = ask(people, offset=28)
    approvals.approve_leave_request(people['manager'], request_id=second)
    execute('UPDATE leave_requests SET from_day=%s,to_day=%s', (today_ist(), today_ist()))
    assert want(people, second).status_code == 409
    assert decide(people, waiting, 'approve').json()['status'] == 'cancelled'


def test_only_approved_ordinary_leave_can_be_asked_back(people):  # noqa: F811
    pending = ask(people)
    assert want(people, pending).status_code == 409
    approvals.reject_leave_request(people['manager'], request_id=pending, decision_note='x')
    assert want(people, pending).status_code == 409
    day = today_ist() + timedelta(days=40)
    birthday = fetch_one("""INSERT INTO leave_requests (employee_id,leave_type,from_day,to_day,days,reason,status,approver_id,
        decided_by,decided_at) VALUES (%s,'birthday',%s,%s,1,'x','approved',%s,%s,now()) RETURNING id""",
        (people['ids']['employee'], day, day, people['ids']['manager'], people['manager'].id))['id']
    assert want(people, birthday).status_code == 403


def test_a_waiting_withdrawal_moves_to_hr_and_to_a_new_manager(people, admin, leave):  # noqa: F811
    waiting = want(people, leave).json()['withdrawal']['id']
    assert escalation.run_escalation_sweep(actor=people['hr']).escalated_count == 0
    people_service.patch_employee(admin, people['ids']['employee'], {'manager_id': people['ids']['new_manager']})
    assert decide(people, waiting, 'approve', 'manager').status_code == 403
    assert messages('withdrawal_reassigned') == [('email', 'new_manager', False), ('slack', 'new_manager', False)]
    execute("UPDATE leave_withdrawals SET requested_at=now()-interval '10 days'")
    response = send(people['hr'], 'leave/jobs/escalate').json()
    assert (response['escalated_count'], response['escalated_request_ids'], response['escalated_withdrawal_ids']) == (1, [], [waiting])
    assert {person for _, person, _ in messages('withdrawal_escalated')} == {'hr', 'new_manager', 'employee'}
    assert send(people['hr'], 'leave/jobs/escalate').json()['escalated_count'] == 0
    assert [row['id'] for row in browser(people['hr']).get(API + 'leave/approvals').json()] == [str(leave)]
    assert decide(people, waiting, 'approve', 'hr').json()['status'] == 'cancelled'


def test_the_team_calendar_shows_the_waiting_withdrawal_to_the_manager_only(people, leave):  # noqa: F811
    want(people, leave)
    day = fetch_one('SELECT from_day FROM leave_requests WHERE id=%s', (leave,))['from_day']
    path = f'{API}leave/calendar?from_day={day}&to_day={day}'
    row, = browser(people['manager']).get(path).json()['leaves']
    assert (row['status'], row['withdrawal']['status']) == ('approved', 'pending')
    assert browser(people['other']).get(path).json()['leaves'] == []


def test_the_database_keeps_one_waiting_withdrawal_and_a_reason_for_refusals(people, leave):  # noqa: F811
    want(people, leave)
    for values in ("'x','pending',NULL,NULL,NULL", f"'x','rejected','{people['hr'].id}',now(),NULL", "' ','pending',NULL,NULL,NULL"):
        with pytest.raises(IntegrityError), transaction.atomic():
            execute(f"""INSERT INTO leave_withdrawals (request_id,approver_id,reason,status,decided_by,decided_at,decision_note)
                VALUES ('{leave}','{people['ids']['manager']}',{values})""")


@pytest.mark.django_db(transaction=True)
def test_two_answers_at_the_same_time_return_the_days_once(people, leave):  # noqa: F811
    waiting = want(people, leave).json()['withdrawal']['id']
    execute('UPDATE leave_withdrawals SET escalated_at=now()')
    barrier = Barrier(3)

    def answer(work, person):
        connections['default'].close()
        try:
            barrier.wait(timeout=15)
            with rls_context(people[person].id):
                work(people[person])
            return 200
        except HttpError as error:
            return error.status_code
        finally:
            connections['default'].close()

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = [pool.submit(answer, lambda actor: withdrawals.approve_withdrawal(actor, withdrawal_id=waiting), 'manager'),
                   pool.submit(answer, lambda actor: withdrawals.approve_withdrawal(actor, withdrawal_id=waiting), 'hr'),
                   pool.submit(answer, lambda actor: requests.cancel_leave_request(actor, request_id=leave), 'hr')]
        assert sorted(result.result(timeout=30) for result in results) == [200, 409, 409]
    assert balance(people) == 10
    assert fetch_one('SELECT COUNT(*) AS n FROM leave_entries WHERE reversal_of=%s', (leave,))['n'] == 1

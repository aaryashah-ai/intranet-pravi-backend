"""Ask for leave, take it back, and decide the requests of others."""
import re
from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID

from ninja.errors import HttpError

from apps.assistant.services.slots import on_leave
from apps.assistant.tasks.engine import AskAgain, Done, Preview, Task, register
from apps.assistant.tasks.fields import Choice, Day, Text, option
from apps.assistant.tools.words import MY_LEAVE, amount, day, days, request_href, working_days
from apps.hrms.queries import employees as employee_queries
from apps.hrms.queries import requests as request_queries
from apps.hrms.services import approvals, calendar, holidays, ledger, requests, withdrawals
from apps.hrms.services.leave_rules import FULL_DAY, earliest_leave_start, is_weekend, needs_no_approval, today_ist
from apps.people.queries.employees import colleagues
from apps.people.queries.team_settings import get_saturdays_off

ORDINARY = 'ordinary'
PARTS = [option(FULL_DAY, 'Whole day'), option('first_half', 'First half'), option('second_half', 'Second half')]


# ---------- ask ----------
def half(text):
    """Which part of a day these words mean. Only "half" when they do not say which one, so the card asks."""
    words = text.casefold().replace('-', ' ').replace('_', ' ')
    first, second = re.search(r'\b(first|1st|morning|forenoon)\b', words), re.search(r'\b(second|2nd|afternoon|evening)\b', words)
    if bool(first) != bool(second):
        return 'first_half' if first else 'second_half'
    return 'half' if first or re.search(r'\bhalf\b', words) else FULL_DAY if re.search(r'\b(whole|full|entire|all)\b', words) else None


def understand_leave(said):
    """"Half day" is a part of the day, also when the AI takes it for a kind of leave, and it is about one day."""
    if 'part' not in said and half(said.get('kind', '')) not in (None, FULL_DAY):
        said = {**said, 'part': said['kind']}
        said.pop('kind')
    part = half(said.get('part', ''))
    if part:
        said = {**said, 'part': part}
    if part not in (None, FULL_DAY) and 'from_day' in said and 'to_day' not in said:
        said = {**said, 'to_day': said['from_day']}
    return said


def kinds(actor, values):
    balance = ledger.get_balance_summary(actor)
    rows = [option(ORDINARY, 'Leave', amount(balance['remaining_after_pending']) + ' left')] if balance['leave_is_active'] else []
    return rows + [option(row['leave_type_id'], row['name'], amount(row['remaining_after_pending']) + ' left') for row in balance['types']]


def left_of(actor, values):
    balance = ledger.get_balance_summary(actor)
    row = balance if values['kind'] == ORDINARY else next(row for row in balance['types'] if str(row['leave_type_id']) == values['kind'])
    return row['remaining_after_pending']


def only_kind(actor, values):
    found = kinds(actor, values)
    return found[0]['value'] if len(found) == 1 else None


def type_id(values):
    return None if values['kind'] == ORDINARY else UUID(values['kind'])


def weekly_off():
    """Says whether a day is a weekly off, by the leave policy."""
    saturdays_off = get_saturdays_off()
    return lambda value: is_weekend(value, saturdays_off)


def next_days(actor, values):
    first = today_ist()
    closed = {row['day'] for row in holidays.list_holidays(from_day=first, to_day=first + timedelta(days=30))}
    return [option(value, 'Today' if value == first else 'Tomorrow' if value == first + timedelta(days=1) else day(value), day(value)
                   if (value - first).days < 2 else '') for value in working_days(first, 5, closed, weekly_off())]


def possible_start(actor, values, value):
    if value < earliest_leave_start(today_ist()):
        raise HttpError(400, f'Leave can start from {day(earliest_leave_start(today_ist()))} on')


def last_days(actor, values):
    first = date.fromisoformat(values['from_day'])
    return [option(value, 'Only this day' if value == first else day(value)) for value in
            dict.fromkeys([first, *working_days(first + timedelta(days=1), 4, off=weekly_off())])]


def possible_end(actor, values, value):
    if value < date.fromisoformat(values['from_day']):
        raise HttpError(400, 'The last day cannot be before the first day')
    if (value - date.fromisoformat(values['from_day'])).days > requests.MAX_REQUEST_SPAN_DAYS:
        raise HttpError(400, 'Leave can last at most 366 days')


def others(actor, values):
    """Who can be told as well, as on the leave form. Nobody is told about leave that needs no approval."""
    try:
        approver = calendar.describe_approver(actor)['employee_id']
    except HttpError:  # The preview says why leave is not possible.
        return []
    return [option(row['id'], row['name'], row['job_title']) for row in colleagues(today_ist())
            if row['user_id'] != actor.id and row['id'] != approver] if approver else []


def one_day(values):
    return 'from_day' in values and values['from_day'] == values.get('to_day')


def apply_preview(actor, values):
    first, last, part = date.fromisoformat(values['from_day']), date.fromisoformat(values['to_day']), values.get('part', FULL_DAY)
    count = calendar.preview_working_days(actor, from_day=first, to_day=last, day_part=part, leave_type_id=type_id(values))
    if count['working_days'] <= 0:
        raise AskAgain('from_day', 'There are no working days in between. Choose other days')
    employee = employee_queries.get_employee_by_user_id(actor.id)
    if request_queries.has_overlapping_request(employee['id'], first, last, day_part=part):
        raise AskAgain('from_day', 'You already have leave or a request on one of these days. Choose other days')
    approver = calendar.describe_approver(actor)
    skipped = [f"{row['name']}" for row in count['excluded_days'] if row['name']]
    rows = [('Working days', amount(count['working_days']) + (f" (without {', '.join(skipped)})" if skipped else '')),
            ('Left afterwards', amount(max(Decimal(0), left_of(actor, values) - count['working_days']))),
            ('Approver', 'HR' if approver['with_hr'] else approver['name'] or 'Not needed, it is approved at once')]
    unpaid = count['unpaid_days']
    return Preview(rows=rows, warnings=[f'Your balance does not cover this. {amount(unpaid)} will be unpaid.'] if unpaid else [],
                   state={'unpaid': str(unpaid)})


def run_apply(actor, draft_id, values, state):
    row = requests.submit_leave_request(
        actor, from_day=date.fromisoformat(values['from_day']), to_day=date.fromisoformat(values['to_day']),
        day_part=values.get('part', FULL_DAY), leave_type_id=type_id(values), accept_unpaid=Decimal(state['unpaid']), reason=values['reason'],
        cc_employee_ids=[UUID(value) for value in values.get('tell', [])])
    return Done('Your leave is approved.' if row['status'] == 'approved' else 'Your request is sent.', request_href(row['id']), 'leave')


# ---------- take back ----------
def request_option(row, own=True):
    return option(row['id'], ('' if own else f"{row['employee_name']}, ") + days(row['from_day'], row['to_day']),
                  f"{row['leave_type_name'] or 'Leave'}, {amount(row['days'])}")


def to_cancel(actor, values):
    rows = requests.list_requests(actor, status='pending', limit=200)
    if needs_no_approval(actor.role):
        rows += later(actor)
    return [request_option(row) for row in rows]


def later(actor):
    return [row for row in requests.list_requests(actor, status='approved', from_day=today_ist(), limit=200) if row['from_day'] > today_ist()]


def to_withdraw(actor, values):
    waiting = [row for row in later(actor) if not (row['withdrawal'] and row['withdrawal']['status'] == 'pending')]
    return [] if needs_no_approval(actor.role) else [request_option(row) for row in waiting]


def run_cancel(actor, draft_id, values, state):
    requests.cancel_leave_request(actor, request_id=UUID(values['request']))
    return Done('Your leave request is cancelled.', MY_LEAVE, 'leave')


def run_withdraw(actor, draft_id, values, state):
    withdrawals.ask_to_withdraw(actor, request_id=UUID(values['request']), reason=values['reason'])
    return Done('Your approver is asked to take back this leave. It counts until they decide.', request_href(values['request']), 'leave')


# ---------- decide ----------
def to_decide(actor, values):
    rows = approvals.list_approval_queue(actor, status='pending', limit=200)
    return [request_option(row, own=False) for row in rows if row['status'] == 'pending']


def decide_preview(actor, values):
    row = approvals.get_approval_detail(actor, request_id=UUID(values['request']))
    feed = calendar.get_calendar_feed(actor, from_day=row['from_day'], to_day=row['to_day'])
    others = {str(leave['employee_id']) for leave in feed['leaves']} - {str(row['employee_id'])}
    away = sorted({name for name, _, _ in on_leave(actor, others, row['from_day'], row['to_day'])})
    rows = [('Reason given', row['reason']), ('Balance now', amount(row['applicant_available_balance'])), ('Also away', ', '.join(away) or 'Nobody you can see')]
    unpaid = row['unpaid_days']
    return Preview(rows=[(label, value) for label, value in rows if value], state={'days': [row['from_day'], row['to_day'], row['days']]},
                   warnings=[f'{amount(unpaid)} of this will be unpaid.'] if unpaid and values['decision'] == 'approve' else [])


def run_decide(actor, draft_id, values, state):
    request_id = UUID(values['request'])
    if values['decision'] == 'approve':
        approvals.approve_leave_request(actor, request_id=request_id)
        return Done('The leave is approved.', request_href(request_id, own=False), 'leave')
    approvals.reject_leave_request(actor, request_id=request_id, decision_note=values['note'])
    return Done('The request is refused.', request_href(request_id, own=False), 'leave')


register(
    Task('apply_leave', 'Ask for leave', 'Send request', (
        Choice('kind', 'Kind', 'Which kind of leave?', options=kinds, default=only_kind),
        Day('from_day', 'First day', 'From which day?', suggest=next_days, allow=possible_start),
        Day('to_day', 'Last day', 'Until which day?', suggest=last_days, allow=possible_end),
        Choice('part', 'Part of the day', 'Which part of the day?', options=lambda actor, values: PARTS, when=one_day, several='',
               default=lambda actor, values: FULL_DAY),
        Text('reason', 'Reason', 'What is the reason? Only your approver and HR see it.'),
        Choice('tell', 'Also tell', 'Who else should know? They see the days, not the reason.', options=others, most=5, skip='Nobody else'),
    ), run_apply, 'You have no kind of leave to ask for.',
        'kind (name of the leave, only if they said one), from_day and to_day (YYYY-MM-DD, the same for one day), part (whole day, first half or '
        'second half; morning is the first half, afternoon the second; "half" only when they do not say which half), reason (why, only if they said it), '
        'tell (names of colleagues to tell as well, or "nobody", only if they said it)',
        preview=apply_preview, understand=understand_leave),
    Task('cancel_leave', 'Cancel a leave request', 'Cancel request', (Choice('request', 'Request', 'Which request?', options=to_cancel),),
         run_cancel, 'You have no request that waits for an answer.', 'request (its request_id, from leave_history)', danger=True),
    Task('withdraw_leave', 'Give back approved leave', 'Ask to withdraw', (
        Choice('request', 'Leave', 'Which leave?', options=to_withdraw), Text('reason', 'Reason', 'Why do you no longer need it?'),
    ), run_withdraw, 'You have no approved leave that is still to come.', 'request (its request_id, from leave_history), reason'),
    Task('decide_leave', 'Decide a leave request', 'Save decision', (
        Choice('request', 'Request', 'Which request?', options=to_decide),
        Choice('decision', 'Decision', 'What do you decide?', options=lambda actor, values: [option('approve', 'Approve'), option('reject', 'Refuse')]),
        Text('note', 'Why', 'Why is it refused? The applicant reads this.', when=lambda values: values.get('decision') == 'reject'),
    ), run_decide, 'No leave request waits for your decision.', 'request (name of the applicant), decision (approve or refuse), note (only when refused)',
        preview=decide_preview),
)

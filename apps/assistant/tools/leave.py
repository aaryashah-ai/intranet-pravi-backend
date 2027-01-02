"""Leave: balances, history, who is away. Reasons only ever go on a card."""
from collections import Counter
from datetime import date, timedelta
from typing import Literal
from uuid import UUID

from ninja import Schema
from ninja.errors import HttpError
from pydantic import Field

from apps.assistant.tools.people import one_person
from apps.assistant.tools.registry import Result, tool
from apps.assistant.tools.words import APPROVALS, MY_LEAVE, amount, day, days, moment, number, request_href
from apps.common import permissions as P
from apps.common.authorization import has_permission
from apps.hrms.queries import employees
from apps.hrms.services import calendar, holidays, ledger, requests
from apps.hrms.services.approvals import get_approval_detail
from apps.hrms.services.leave_rules import today_ist, DEFAULT_SATURDAYS_OFF, is_weekend
from apps.people.queries.team_settings import get_saturdays_off
from apps.hrms.services.leave_types import list_types
from apps.people.services.team_settings import company_view

MY_PAGE, TEAM_PAGE = {'label': 'My leave', 'href': MY_LEAVE}, {'label': 'My team', 'href': APPROVALS}


class Nothing(Schema):
    pass


class Person(Schema):
    person: str = Field('', max_length=100, description='Name of a colleague. Empty for the person who asks.')


class Period(Schema):
    from_day: date
    to_day: date


class History(Schema):
    whose: Literal['mine', 'team', 'everyone'] = Field('mine', description='"team" is the people whose leave they manage')
    person: str = Field('', max_length=100, description='Only this colleague. Needs whose=team or everyone')
    status: Literal['pending', 'approved', 'rejected', 'cancelled'] | None = None
    from_day: date | None = None
    to_day: date | None = None


class Request(Schema):
    request_id: UUID


class Plan(Schema):
    leave_days: int = Field(1, ge=1, le=5, description='How many days of leave they want to use')


def employee_id_of(actor):
    employee = employees.get_employee_by_user_id(actor.id)
    return employee and employee['id']


def balance_lines(summary):
    lines = [] if not summary['leave_is_active'] else [('Leave', summary)]
    return lines + [(row['name'], row) for row in summary['types']]


@tool('Leave balance of the person who asks, or of a colleague when they may see balances.', step='Checking the balance', params=Person)
def leave_balance(actor, params):
    # Whoever may not see balances is stopped before the name is looked up.
    if params.person:
        ledger.require_balance_access(actor)
    person = one_person(params.person) if params.person else None
    summary = ledger.get_balance_summary(actor, employee_id=person and person['id'])
    # One number for what is left, the one on the card. With two, the AI picked the other one.
    rows = [{'name': name, 'days_left': number(row['remaining_after_pending']),
             'days_asked_for_and_not_yet_decided': number(row['pending_days']), 'taken': number(abs(row['total_taken'])),
             'unpaid': number(row['unpaid_days'])} for name, row in balance_lines(summary)]
    card = {'type': 'facts', 'title': f"Leave balance{' of ' + person['name'] if person else ''}",
            'rows': [{'label': name, 'value': amount(row['remaining_after_pending']) + ' left'
                      + (f", {amount(row['pending_days'])} waiting for approval" if row['pending_days'] else '')} for name, row in balance_lines(summary)]}
    return Result({'whose': person['name'] if person else 'own', 'balances': rows}, cards=[card], sources=[] if person else [MY_PAGE])


@tool('Leave requests and leave history: own, of the team, or of everyone. Without reasons; the person sees those on the page.',
      step='Reading the leave requests', params=History)
def leave_history(actor, params):
    if params.person and params.whose == 'mine':
        raise HttpError(400, 'Use whose=team or whose=everyone together with a name')
    scope = {'mine': 'mine', 'team': 'team', 'everyone': 'all'}[params.whose]
    person = one_person(params.person) if params.person else None
    rows = requests.list_requests(actor, scope=scope, employee_id=person and person['id'], status=params.status,
                                  from_day=params.from_day, to_day=params.to_day, limit=50)
    own, me = scope == 'mine', employee_id_of(actor)
    found = [{'request_id': row['id'], 'person': row['employee_name'], 'days': days(row['from_day'], row['to_day']),
              'working_days': number(row['days']), 'status': row['status'], 'decided_by': row['decided_by_name'],
              # The kind of leave can be about health, so only the person's own is sent.
              **({'kind': row['leave_type_name'] or 'Leave'} if own else {})} for row in rows]
    card = {'type': 'list', 'title': {'mine': 'Your leave', 'team': 'Leave of your team', 'all': 'Leave requests'}[scope], 'items': [
        {'title': ('' if own else f"{row['employee_name']}: ") + days(row['from_day'], row['to_day']),
         'note': f"{row['leave_type_name'] or 'Leave'} · {amount(row['days'])} · {row['status']}", 'href': request_href(row['id'], own=row['employee_id'] == me)}
        for row in rows]}
    more = len(rows) == 50
    totals = Counter()
    for row in rows:
        totals[row['employee_name'], row['from_day'].year, row['status']] += row['days']
    told = {'requests': found, 'more_exist': more}
    if not more:  # Half a list would give a wrong total.
        told |= {'totals': [{'person': person, 'year': year, 'status': status, 'working_days': number(total)}
                            for (person, year, status), total in totals.items()],
                 'totals_note': 'A year is that of the first day. Birthday and anniversary leave is included, although it does not use the balance.'}
    return Result(told, cards=[card] if rows else [], sources=[MY_PAGE] if own else [TEAM_PAGE] if rows else [])


@tool('Shows one leave request with its reason to the person. The reason is private: you are not told it.',
      step='Opening the request', params=Request)
def show_leave_request(actor, params):
    row = requests.get_request_detail(actor, request_id=params.request_id)
    facts = [('Days', f"{days(row['from_day'], row['to_day'])} ({amount(row['days'])})"), ('Status', row['status'].capitalize()),
             ('Kind', row['leave_type_name']), ('Reason', row['reason']), ('Approver', row['approver_name']), ('Answer', row['decision_note'])]
    # Someone who was only copied in does not get the unpaid days. It is not leave of their team.
    own = row['unpaid_days'] is None or row['employee_id'] == employee_id_of(actor)
    card = {'type': 'facts', 'title': f"Leave of {row['employee_name']}", 'href': request_href(row['id'], own=own), 'private': True,
            'rows': [{'label': label, 'value': value} for label, value in facts if value]}
    return Result({'person': row['employee_name'], 'status': row['status'], 'note': 'Shown to the person on a card.'},
                  cards=[card], record_id=row['id'])


@tool('Who is away between two days, as far as this person may see it, and company holidays.', step='Checking who is away', params=Period)
def who_is_away(actor, params):
    feed = calendar.get_calendar_feed(actor, from_day=params.from_day, to_day=params.to_day)
    away = [{'person': row['employee_name'], 'days': days(row['from_day'], row['to_day']), 'status': row['status']}
            for row in feed['leaves'] if row['status'] in ('approved', 'pending') and not row['working']]
    # Birthday and anniversary leave is only said to be leave: the dates are private.
    away += [{'person': row['employee_name'], 'days': day(row['day']), 'status': 'approved'} for row in feed['birthdays'] if row['on_leave']]
    decides = has_permission(actor, P.LEAVE_REQUESTS_READ) or any(row['access'] == 'manager' for row in feed['people'])
    return Result({'away': away[:100], 'people_visible': len(feed['people']), 'note': 'Only people whose leave this person may see are included.',
                   'holidays': [{'day': day(row['day']), 'name': row['name']} for row in feed['holidays']]}, sources=[TEAM_PAGE if decides else MY_PAGE])


@tool('Leave rules: how much is given and when, what is carried over, kinds of leave, holidays of this year, and who approves '
      'the leave of the person who asks.', step='Reading the leave rules', params=Nothing)
def leave_rules(actor, params):
    policy, today = company_view(), today_ist()
    try:
        approver = calendar.describe_approver(actor)
        approves = 'HR' if approver['with_hr'] else approver['name'] or 'Nobody, it is approved at once'
    except HttpError:  # No employee record, or nobody to approve.
        approves = 'Unknown'
    return Result({
        'who_approves': approves,
        'ordinary_leave': {'days': policy['leave_days'], 'every': policy['leave_every'], 'next_credit': policy['leave_next_credit'],
                           'most_days_carried_over': policy['leave_carry_limit']} if policy['leave_is_active'] else None,
        'other_kinds': [{'name': row['name'], 'days': row.get('leave_days'), 'every': row.get('leave_every')} for row in list_types()],
        'holidays': [{'day': day(row['day']), 'name': row['name']} for row in holidays.list_holidays(year=today.year)
                     + holidays.list_holidays(year=today.year + 1) if row['day'] >= today],
    }, sources=[MY_PAGE])


def long_breaks(closed, today, use, until, saturdays_off=DEFAULT_SATURDAYS_OFF):
    """Stretches off for `use` days of leave, longest first. A day is off when it is a weekend or a holiday."""
    def off(value):
        return is_weekend(value, saturdays_off) or value in closed
    found, first = {}, today + timedelta(days=1)
    while first <= until:
        if not off(first):
            leave, cursor = [], first
            while len(leave) < use:  # Take the working days in a row, going over what is off anyway.
                if not off(cursor):
                    leave.append(cursor)
                cursor += timedelta(days=1)
            start, end = first, cursor - timedelta(days=1)
            while off(start - timedelta(days=1)) and start - timedelta(days=1) > today:
                start -= timedelta(days=1)
            while off(end + timedelta(days=1)):
                end += timedelta(days=1)
            found.setdefault((start, end), leave)
        first += timedelta(days=1)
    return sorted(((start, end, leave) for (start, end), leave in found.items()), key=lambda item: (item[0] - item[1], item[0]))


@tool('Finds the longest breaks in the next six months for a few days of leave, using weekends and holidays.',
      step='Looking for long weekends', params=Plan)
def plan_time_off(actor, params):
    today = today_ist()
    until = today + timedelta(days=183)
    closed = {row['day']: row['name'] for row in holidays.list_holidays(from_day=today, to_day=until + timedelta(days=30))}
    best = [{'off': days(start, end), 'days_in_a_row': (end - start).days + 1, 'leave_on': [str(value) for value in leave],
             'holidays': sorted({closed[start + timedelta(days=n)] for n in range((end - start).days + 1) if start + timedelta(days=n) in closed})}
            for start, end, leave in long_breaks(closed, today, params.leave_days, until, get_saturdays_off())[:5]]
    return Result({'best': best}, sources=[MY_PAGE])


@tool('Facts for deciding a leave request: the balance of the applicant and who else is away then. Facts only: never say whether to approve.',
      step='Checking who else is away', params=Request)
def leave_decision_facts(actor, params):
    row = get_approval_detail(actor, request_id=params.request_id)
    feed = calendar.get_calendar_feed(actor, from_day=row['from_day'], to_day=row['to_day'])
    others = sorted({leave['employee_name'] for leave in feed['leaves']
                     if leave['status'] == 'approved' and leave['employee_id'] != row['employee_id']})
    return Result({'person': row['employee_name'], 'days': days(row['from_day'], row['to_day']), 'working_days': number(row['days']),
                   'status': row['status'], 'asked_at': moment(row['requested_at']), 'unpaid_days': number(row['unpaid_days']),
                   'balance_now': number(row['applicant_available_balance']), 'also_away': others, 'people_visible': len(feed['people'])},
                  sources=[{'label': 'The request', 'href': request_href(row['id'], own=False)}], record_id=row['id'])

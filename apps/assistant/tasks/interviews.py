"""Schedule, move, cancel and confirm interviews."""
from datetime import date, time, timedelta

from django.utils import timezone
from ninja.errors import HttpError

from apps.common import permissions as P
from apps.assistant.queries.hiring import booked, busy
from apps.assistant.services.slots import free_times, on_leave, span
from apps.assistant.tasks.engine import Done, Preview, Task, register
from apps.assistant.tasks.fields import Choice, Clock, Day, Text, option
from apps.assistant.tools.registry import with_any
from apps.assistant.tools.words import candidate_href, clock, day, days, moment, working_days
from apps.common.authorization import has_permission
from apps.hrms.services.holidays import list_holidays
from apps.people.services import employees
from apps.people.services.common import found, today
from apps.recruitment.api.interview_schemas import Cancel, Confirmation, Reschedule, Schedule
from apps.recruitment.queries import applications
from apps.recruitment.queries import interviews as interview_queries
from apps.recruitment.services import interviews

LENGTHS = ('30', '45', '60', '90')
MEETING = {'google_meet': 'Google Meet', 'zoom': 'Zoom', 'in_person': 'In person'}
YES_NO = [option('yes', 'Yes'), option('no', 'No')]


# ---------- who and what ----------
def waiting(actor, values):
    page = applications.page(actor, search='', job_id=None, department_id=None, step='schedule_pending', channel=None, limit=500, offset=0)
    return [option(row['id'], row['full_name'], f"{row['job_title']}, round {row['round']}") for row in page['items']]


def application(actor, values):
    return found(applications.get(actor, values['candidate']), 'Application')


def interviewers(actor, values):
    """People with permission to take interviews. The hiring manager of the job comes first."""
    people = employees.directory(actor, permission=P.INTERVIEW, limit=500, offset=0)['items']
    manager = application(actor, values)['hiring_manager_id']
    people.sort(key=lambda row: row['id'] != manager)
    return [option(row['id'], row['name'], f"Hiring manager, {row['job_title']}" if row['id'] == manager else row['job_title']) for row in people]


def upcoming(actor, values):
    now = timezone.now()
    return [booking_option(row) for row in booked(actor.id, interviews.sees_all(actor), now, now + timedelta(days=366))]


def held(actor, values):
    now = timezone.now()
    rows = booked(actor.id, has_permission(actor, P.INTERVIEWS_READ), now - timedelta(days=60), now)
    return [booking_option(row) for row in rows if row['ends_at'] <= now and row['took_place'] is None
            and row['step'] == 'scheduled' and row['round'] == row['current_round']]


def booking_option(row):
    return option(row['id'], row['full_name'], f"Round {row['round']}, {moment(row['starts_at'])}, {', '.join(row['interviewers'])}")


def booking(actor, values):
    return interviews.scoped(actor, values['interview'])


def panel_of(actor, values):
    if 'interview' in values:
        return [row['id'] for row in interview_queries.panel(values['interview'])]
    return values['interviewers']


# ---------- when ----------
def possible_day(actor, values, value):
    if not today() <= value <= today() + timedelta(days=366):
        raise HttpError(400, 'Choose a day from today on, within a year')


def suggested_days(actor, values):
    first = today()
    closed = {row['day'] for row in list_holidays(from_day=first, to_day=first + timedelta(days=30))}
    choices = working_days(first, 6, closed)
    away = on_leave(actor, panel_of(actor, values), choices[0], choices[-1])
    length = int(values.get('minutes', 60))
    found_days = []
    for value in choices:
        names = [name for name, start, end in away if start <= value <= end]
        free = free_times(value, length, panel_of(actor, values), values.get('interview'))
        if free or value != first:
            found_days.append(option(value, day(value), f"{', '.join(names)} on leave" if names else f'{len(free)} free times'))
    return found_days[:5]


def suggested_times(actor, values):
    chosen = date.fromisoformat(values['day'])
    return [option(f'{value:%H:%M}', clock(value)) for value in free_times(
        chosen, int(values['minutes']), panel_of(actor, values), values.get('interview'))]


def possible_time(actor, values, value):
    start, end = span(date.fromisoformat(values['day']), value, int(values['minutes']))
    if start <= timezone.now():
        raise HttpError(400, 'This time is over. Choose a later one')
    if interview_queries.conflict(panel_of(actor, values), start, end, values.get('interview')):
        raise HttpError(409, 'An interviewer already has an interview then')


def when(values):
    return span(date.fromisoformat(values['day']), time.fromisoformat(values['time']), int(values['minutes']))


def cautions(actor, values):
    chosen, at = date.fromisoformat(values['day']), time.fromisoformat(values['time'])
    warnings = [f'{name} is on leave ({days(start, end)}).' for name, start, end in on_leave(actor, panel_of(actor, values), chosen, chosen)]
    warnings += [f"{row['name']} is a holiday." for row in list_holidays(from_day=chosen, to_day=chosen)]
    if chosen.weekday() >= 5:
        warnings.append('This is a weekend.')
    if not time(8) <= at <= time(20):
        warnings.append('This is outside normal working hours.')
    return warnings


def lengths(actor, values):
    current = str(current_length(actor, values)) if 'interview' in values else None
    return [option(value, f'{value} minutes') for value in sorted({*LENGTHS, *([current] if current else [])}, key=int)]


def current_length(actor, values):
    row = booking(actor, values)
    return round((row['ends_at'] - row['starts_at']).total_seconds() / 60)


# ---------- schedule ----------
def schedule_preview(actor, values):
    row = application(actor, values)
    first = interview_queries.employee(values['interviewers'][0])
    return Preview(rows=[('Job', row['job_title']), ('Round', str(row['round'])), ('Meeting', MEETING.get(first and first['meeting_provider'], 'Google Meet'))],
                   warnings=cautions(actor, values), state={'round': row['round']})


def run_schedule(actor, draft_id, values, state):
    start, end = when(values)
    interviews.schedule(actor, values['candidate'], Schedule(
        request_id=draft_id, starts_at=start, ends_at=end, round=state['round'], panel_ids=values['interviewers'],
        feedback_needed=values['feedback'] == 'yes'))
    return Done(f'The interview is booked for {moment(start)}.', candidate_href(values['candidate']), 'recruitment', values['candidate'])


# ---------- change ----------
def change_preview(actor, values):
    row = booking(actor, values)
    rows = [('Now', moment(row['starts_at']))]
    return Preview(rows=rows, warnings=cautions(actor, values) if 'day' in values else [], state={'revision': row['revision']})


def run_move(actor, draft_id, values, state):
    start, end = when(values)
    row = interviews.update_time(actor, values['interview'], Reschedule(
        request_id=draft_id, starts_at=start, ends_at=end, reason=values['reason'], expected_revision=state['revision']))
    return Done(f'The interview is moved to {moment(start)}.', candidate_href(row['application_id']), 'recruitment', row['application_id'])


def run_cancel(actor, draft_id, values, state):
    row = interviews.update_time(actor, values['interview'], Cancel(
        request_id=draft_id, reason=values['reason'], expected_revision=state['revision']), cancel=True)
    return Done('The interview is cancelled.', candidate_href(row['application_id']), 'recruitment', row['application_id'])


def run_confirm(actor, draft_id, values, state):
    row = interviews.confirm(actor, values['interview'], Confirmation(
        request_id=draft_id, took_place=values['held'] == 'yes', reason=values.get('reason')))
    message = 'Saved that the interview took place.' if values['held'] == 'yes' else 'Saved that it did not take place. It can be booked again.'
    return Done(message, candidate_href(row['application_id']), 'recruitment', row['application_id'])


LENGTH = Choice('minutes', 'Length', 'How long?', options=lengths, default=lambda actor, values: '60')
SAME_LENGTH = Choice('minutes', 'Length', 'How long?', options=lengths, default=lambda actor, values: str(current_length(actor, values)))
DAY = Day('day', 'Day', 'On which day?', suggest=suggested_days, allow=possible_day)
TIME = Clock('time', 'Time', 'At what time?', suggest=suggested_times, allow=possible_time)
NO_INTERVIEWS = 'There are no booked interviews you can change.'

register(
    Task('schedule_interview', 'Schedule an interview', 'Book interview', (
        Choice('candidate', 'Candidate', 'Which candidate?', options=waiting),
        Choice('interviewers', 'Interviewers', 'Who takes the interview? Choose one or two.', options=interviewers, most=2),
        LENGTH, DAY, TIME,
        Choice('feedback', 'Feedback needed', 'Do the interviewers have to give feedback?', options=lambda actor, values: YES_NO,
               default=lambda actor, values: 'yes'),
    ), run_schedule, 'No candidate waits for an interview to be scheduled.',
        'candidate (name), interviewers (one or two names), day (YYYY-MM-DD), time (HH:MM, 24 hours), minutes (30, 45, 60 or 90), feedback ("no" only when they say that none is needed, else leave it out)',
        preview=schedule_preview, allowed=with_any(P.INTERVIEWS_CREATE)),
    Task('move_interview', 'Move an interview', 'Move interview', (
        Choice('interview', 'Interview', 'Which interview?', options=upcoming), SAME_LENGTH, DAY, TIME,
        Text('reason', 'Reason', 'Why is it moved?'),
    ), run_move, NO_INTERVIEWS, 'interview (name of the candidate), day (YYYY-MM-DD), time (HH:MM), minutes, reason',
        preview=change_preview, allowed=with_any(P.INTERVIEWS_UPDATE, P.CANDIDATES_UPDATE)),
    Task('cancel_interview', 'Cancel an interview', 'Cancel interview', (
        Choice('interview', 'Interview', 'Which interview?', options=upcoming), Text('reason', 'Reason', 'Why is it cancelled?'),
    ), run_cancel, NO_INTERVIEWS, 'interview (name of the candidate), reason',
        preview=change_preview, allowed=with_any(P.INTERVIEWS_DELETE), danger=True),
    Task('confirm_interview', 'Did the interview take place?', 'Save', (
        Choice('interview', 'Interview', 'Which interview?', options=held),
        Choice('held', 'Took place', 'Did it take place?', options=lambda actor, values: YES_NO),
        Text('reason', 'Reason', 'What happened?', when=lambda values: values.get('held') == 'no'),
    ), run_confirm, 'No interview waits to be confirmed.', 'interview (name of the candidate), held (yes or no), reason (only when no)',
        allowed=with_any(P.INTERVIEW, P.INTERVIEWS_UPDATE)),
)

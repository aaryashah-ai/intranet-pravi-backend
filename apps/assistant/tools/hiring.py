"""Candidates, jobs and interviews. Everything goes through the scope of the candidate pages."""
from datetime import date, datetime, time, timedelta
from typing import Literal
from uuid import UUID

from ninja import Schema
from ninja.errors import HttpError
from pydantic import Field

from apps.common import permissions as P
from apps.assistant.queries import hiring as queries
from apps.assistant.services import summaries
from apps.assistant.tools.registry import Result, tool, with_any
from apps.assistant.tools.words import LOCAL, STEPS, candidate_href, job_href, moment, short, step
from apps.common.authorization import has_permission
from apps.people.services.common import found
from apps.recruitment.queries import applications, jobs, screening
from apps.recruitment.services import interviews
from apps.recruitment.services.access_log import record_open
from apps.recruitment.services.screening import require_access
from apps.recruitment.services.workflow import get_history

CANDIDATES = with_any(P.CANDIDATES_READ, P.REVIEW, P.INTERVIEW, P.INTERVIEWS_READ)
INTERVIEWS = with_any(P.CANDIDATES_READ, P.INTERVIEW, P.INTERVIEWS_READ)
MOST = 25


class Find(Schema):
    name: str = Field('', max_length=200, description='Part of the name of the candidate')
    job: str = Field('', max_length=200, description='Part of the job title')
    step: Literal[tuple(STEPS)] | None = None


class Candidate(Schema):
    application_id: UUID


class Private(Candidate):
    what: Literal['contact', 'pay', 'calls'] = Field(description='contact: email and phone. pay: current and expected. calls: notes of screening calls')


class Pipeline(Schema):
    job: str = Field('', max_length=200, description='Part of the job title. Empty for all jobs')
    waiting_more_than_days: int = Field(5, ge=0, le=365, description='Name candidates who have been at their step for longer than this')


class Jobs(Schema):
    status: Literal['draft', 'open', 'on_hold', 'closed'] | None = 'open'
    title: str = Field('', max_length=200)


class Period(Schema):
    from_day: date
    to_day: date


class Summary(Candidate):
    kind: Literal['candidate', 'round', 'rounds', 'prepare'] = Field(description=(
        'candidate: from the résumé. round: feedback of one interview round. rounds: feedback of all rounds. '
        'prepare: brief for an interviewer before the interview'))
    round: int | None = Field(None, ge=1, le=6, description='Only for kind=round')


@tool('Finds candidates this person may see, by name, job or step. Gives the application_id that other tools need.',
      step='Looking for candidates', params=Find, allowed=CANDIDATES)
def find_candidates(actor, params):
    # The page filters by the id of a job. Several jobs, or versions of one, can have the same title.
    wanted = list(dict.fromkeys(row['job_id'] for row in queries.by_step(actor, params.job)))[:10] if params.job else [None]
    pages = [applications.page(actor, search=params.name, job_id=job_id, department_id=None, step=params.step, channel=None,
                               limit=MOST, offset=0) for job_id in wanted]
    rows, total = [row for page in pages for row in page['items']], sum(page['total'] for page in pages)
    return Result({'total': total, 'candidates': [
        {'application_id': row['id'], 'name': row['full_name'], 'job': row['job_title'], 'step': step(row), 'since': moment(row['step_since'])}
        for row in rows[:MOST]]},
        cards=[{'type': 'list', 'title': 'Candidates', 'items': [
            {'title': row['full_name'], 'note': f"{row['job_title']} · {step(row)}", 'href': candidate_href(row['id'])} for row in rows[:MOST]]}] if rows else [])


@tool('Where one candidate is in the process, their experience, studies and history. Without contact details, pay or call notes.',
      step='Reading the candidate', params=Candidate, allowed=CANDIDATES)
def candidate_details(actor, params):
    row = found(applications.get(actor, params.application_id), 'Application')
    record_open(actor, row['id'], 'profile')
    history = get_history(actor, row['id'])
    return Result({
        'name': row['full_name'], 'job': row['job_title'], 'step': step(row), 'since': moment(row['step_since']),
        'applied_at': moment(row['applied_at']), 'city': row['city'], 'experience_years': row['experience_years'],
        'notice_period_days': row['notice_period_days'], 'degree': row['degree'], 'masters': row['masters'],
        'has_resume': bool(applications.resumes(row['id'])),
        'history': [{'step': STEPS.get(event['to_stage'], event['to_stage']), 'at': moment(event['changed_at'])} for event in history['stages'][-15:]],
    }, sources=[{'label': row['full_name'], 'href': candidate_href(row['id'])}], record_id=row['id'])


def money(value):
    return None if value is None else f'₹{value:,}'


@tool('Shows contact details, pay or call notes of a candidate to the person, on a card. These are private: you are not told them.',
      step='Opening the details', params=Private, allowed=CANDIDATES)
def show_private_details(actor, params):
    row = require_access(actor, params.application_id) if params.what != 'contact' else found(
        applications.get(actor, params.application_id), 'Application')
    record_open(actor, row['id'], 'profile' if params.what == 'contact' else 'calls')
    if params.what == 'contact':
        facts = [('Email', row['email']), ('Phone', row['phone'])]
    else:
        calls = screening.history(row['id'], 10, 0)['items']
        if params.what == 'pay':
            latest = next((call for call in calls if call['expected_pay'] is not None or call['current_pay'] is not None), {})
            facts = [('Current pay', money(latest.get('current_pay'))), ('Expected pay', money(latest.get('expected_pay')))]
        else:
            facts = [(moment(call['called_at']), call['notes'] or call['outcome'].replace('_', ' ')) for call in calls]
    facts = [{'label': label, 'value': str(value)} for label, value in facts if value]
    title = {'contact': 'Contact details', 'pay': 'Pay', 'calls': 'Screening calls'}[params.what]
    card = {'type': 'facts', 'title': f"{title} of {row['full_name']}", 'rows': facts or [{'label': title, 'value': 'Nothing is recorded'}],
            'href': candidate_href(row['id']), 'private': True}
    return Result({'note': 'Shown to the person on a card. You do not know the values.'}, cards=[card], record_id=row['id'])


@tool('How many candidates are at each step of each job, and who has not moved for a while.', step='Counting candidates',
      params=Pipeline, allowed=CANDIDATES)
def pipeline(actor, params):
    grouped = {}
    for row in queries.by_step(actor, params.job):
        job = grouped.setdefault(row['job_id'], {'job': row['job_title'], 'version': row['version_no'], 'total': 0, 'steps': {}})
        job['total'] += row['count']
        job['steps'][step(row)] = job['steps'].get(step(row), 0) + row['count']
    stuck = queries.waiting_longest(actor, params.job, params.waiting_more_than_days, MOST)
    everything = has_permission(actor, P.CANDIDATES_READ)
    card = {'type': 'list', 'title': f'Not moved for more than {params.waiting_more_than_days} days', 'items': [
        {'title': row['full_name'], 'note': f"{row['job_title']} · {step(row)} · since {short(row['since'])}", 'href': candidate_href(row['id'])} for row in stuck]}
    return Result({'jobs': list(grouped.values()), 'not_moved': [
        {'application_id': row['id'], 'name': row['full_name'], 'job': row['job_title'], 'step': step(row), 'since': moment(row['since'])} for row in stuck],
        **({} if everything else {'note': 'Counts only the candidates this person may see, not everyone.'})},
        cards=[card] if stuck else [], sources=[{'label': job['job'], 'href': job_href(key)} for key, job in list(grouped.items())[:3]])


@tool('The jobs of the company with their status and number of candidates.', step='Reading the jobs', params=Jobs, allowed=with_any(P.JOBS_READ))
def list_jobs(actor, params):
    page = jobs.page(status=params.status, department_id=None, search=params.title, limit=50, offset=0)
    return Result({'total': page['total'], 'jobs': [
        {'title': row['title'], 'version': row['version_no'], 'status': row['status'], 'department': row['department_name'],
         'location': row['location'], 'candidates': row['candidate_count']} for row in page['items']]},
        sources=[{'label': row['title'], 'href': job_href(row['id'])} for row in page['items'][:3]])


@tool('Booked interviews between two days. Interviewers get their own; people who schedule get all.', step='Reading the interviews',
      params=Period, allowed=INTERVIEWS)
def list_interviews(actor, params):
    if not timedelta(0) <= params.to_day - params.from_day <= timedelta(days=92):
        raise HttpError(400, 'Choose at most three months')
    first = datetime.combine(params.from_day, time.min, LOCAL)
    last = datetime.combine(params.to_day + timedelta(days=1), time.min, LOCAL)
    rows = queries.booked(actor.id, interviews.sees_all(actor), first, last)
    return Result({'interviews': [
        {'interview_id': row['id'], 'application_id': row['application_id'], 'candidate': row['full_name'], 'job': row['job_title'],
         'round': row['round'], 'when': moment(row['starts_at']), 'interviewers': row['interviewers']} for row in rows]},
        cards=[{'type': 'list', 'title': 'Interviews', 'items': [
            {'title': f"{row['full_name']}, round {row['round']}", 'note': f"{short(row['starts_at'], True)} · {', '.join(row['interviewers'])}",
             'href': candidate_href(row['application_id'])} for row in rows]}] if rows else [])


@tool('Writes a summary card for the person: of a candidate, of the feedback of one or all rounds, or a brief before an interview. '
      'You do not get the text. Do not summarise a candidate yourself.', step='Collecting what you may see', params=Summary, allowed=CANDIDATES)
def summarize(actor, params):
    material = summaries.collect(actor, params.application_id, params.kind, params.round)
    return Result({'note': 'The summary is on a card for the person. Do not repeat or judge it.'}, material=material, record_id=params.application_id)

"""What waits for the person."""
from ninja import Schema

from apps.assistant.tools.registry import Result, tool
from apps.assistant.tools.words import APPROVALS, ATS, JOINERS, candidate_href, days, job_href, short
from apps.hrms.services import approvals
from apps.recruitment.services import todo as hiring

WORK = {
    'applied': 'Assign a reviewer', 'shortlist': 'Review the resume', 'screening': 'Screening call', 'callback': 'Call back',
    'screened': 'Send for approval', 'approval': 'Approve for interview', 'schedule': 'Schedule the interview',
    'interview': 'Take the interview', 'confirm': 'Confirm that the interview took place', 'feedback': 'Give feedback',
    'skip_request': 'Answer the request to skip feedback', 'decide': 'Decide after the feedback', 'offer_call': 'Call about the offer',
    'offer_email': 'Send the offer email', 'offer_email_failed': 'The offer email failed, send it again',
    'offer_answer': 'Get the answer to the offer', 'on_hold': 'On hold, decide', 'joining': 'Did they join?',
    'posting': 'Post the job on more sites', 'onboarding_start': 'Start onboarding', 'onboarding_help': 'Account needs help',
    'onboarding_verify': 'Verify the onboarding forms', 'onboarding_late': 'Onboarding forms are late',
    'onboarding_document': 'Check a new document', 'onboarding_missing': 'Document still missing',
}


def href(row, one):
    """Onboarding lines belong to a person, not to a job."""
    if row.get('job_id') is None:
        return f"{JOINERS}/{row['onboarding_id']}" if one and row.get('onboarding_id') else JOINERS
    return candidate_href(row['application_id']) if one else job_href(row['job_id'])


class Nothing(Schema):
    pass


def items(actor):
    """Everything waiting, in the order of the overview page. Leave decisions come after hiring."""
    found = []
    for row in hiring.lines(actor):
        one = row['count'] == 1 and row['candidate_name']
        about = row['candidate_name'] if one else None if row['kind'] == 'posting' else f"{row['count']} {'candidates' if row.get('job_id') else 'new joiners'}"
        work = WORK[row['kind']]
        found.append({
            'kind': row['kind'], 'count': row['count'],
            'title': work + (f"{'' if work.endswith('?') else ':'} {about}" if about else ''),
            'note': f"{row['job_title']}" + (f", round {row['round']}" if row.get('round') else '') + f" · {short(row['since'], True) if row['kind'] == 'interview' else f"since {short(row['since'])}"}",
            'href': href(row, one),
        })
    for row in approvals.list_approval_queue(actor, status='pending', limit=50):
        withdrawal = row['status'] != 'pending'
        found.append({
            'kind': 'leave', 'count': 1,
            'title': f"Decide the {'withdrawal of leave' if withdrawal else 'leave request'}: {row['employee_name']}",
            'note': days(row['from_day'], row['to_day']), 'href': f"{APPROVALS}/{row['id']}",
        })
    return found


@tool('Everything that waits for this person now: interviews, reviews, feedback, calls, offers and leave requests to decide.',
      step='Looking at your to-do list', params=Nothing)
def my_todo(actor, params):
    found = items(actor)
    if not found:
        return Result({'waiting': [], 'note': 'Nothing waits for this person.'})
    card = {'type': 'list', 'title': 'Pending work', 'items': found}  # the page groups them by kind, like the to-do
    return Result({'total': sum(item['count'] for item in found), 'waiting': [{key: item[key] for key in ('title', 'note')} for item in found[:30]]},
                  cards=[card], sources=[{'label': 'Overview', 'href': ATS}])

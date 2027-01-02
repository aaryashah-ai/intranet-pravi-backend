"""What waits for the person."""
from ninja import Schema

from apps.assistant.tools.registry import Result, tool
from apps.assistant.tools.words import APPROVALS, ATS, JOINERS, candidate_href, days, job_href, short
from apps.hrms.services import approvals
from apps.recruitment.services import todo as hiring

WORK = {  # As on the overview page of the ATS.
    'applied': 'Assign Reviewer', 'shortlist': 'Review Resume', 'screening': 'Screening Call', 'callback': 'Callback',
    'screened': 'Send for Approval', 'approval': 'Approve for Interview', 'schedule': 'Schedule Interview',
    'interview': 'Interview', 'confirm': 'Confirm Interview', 'feedback': 'Give Feedback',
    'skip_request': 'Respond to Skip Request', 'decide': 'Decide After Feedback', 'offer_call': 'Offer Call',
    'offer_email': 'Send Offer Email', 'offer_email_failed': 'Resend Failed Offer Email',
    'offer_answer': 'Record Offer Response', 'on_hold': 'Decide on Hold', 'joining': 'Confirm Joining',
    'posting': 'Post Job on More Sites', 'onboarding_start': 'Start Onboarding', 'onboarding_help': 'Account Needs Attention',
    'onboarding_verify': 'Verify Onboarding Forms', 'onboarding_late': 'Overdue Onboarding Forms',
    'onboarding_document': 'Check New Document', 'onboarding_missing': 'Missing Document',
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
            'title': f'{work}: {about}' if about else work,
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
    sources = [{'label': 'Overview', 'href': ATS}] if any(item['kind'] != 'leave' for item in found) else []
    sources += [{'label': 'My team', 'href': APPROVALS}] if any(item['kind'] == 'leave' for item in found) else []
    return Result({'total': sum(item['count'] for item in found), 'waiting': [{key: item[key] for key in ('title', 'note')} for item in found[:30]]},
                  cards=[card], sources=sources)

"""How to do something in the intranet. Only pages this person can open."""
from ninja import Schema

from apps.assistant.tools.people import PEOPLE_PAGES
from apps.common import permissions as P
from apps.assistant.tools.registry import Result, anyone, tool, with_any

HIRING = with_any(P.CANDIDATES_READ, P.REVIEW, P.INTERVIEW, P.INTERVIEWS_READ, P.JOBS_READ)
GUIDE = (
    (anyone, 'Ask for leave, add a certificate, cancel or withdraw leave, see the balance and history', '/leave/overview',
     'Choose "Request leave". Documents such as a medical certificate are added in that form. Open a request to cancel or withdraw it.'),
    (anyone, 'Decide leave requests of the people who report to you', '/leave/approvals',
     'Open a request to approve all or part of it, or to refuse it with a reason.'),
    (anyone, 'See your own team and who reports to whom', '/leave/approvals', 'Open "My team". People who manage a team choose "Structure" there.'),
    (PEOPLE_PAGES, 'Find teams and who reports to whom', '/people/teams', 'Open a team to see its people.'),
    (HIRING, 'See what waits for you in hiring', '/recruitment', 'Every line opens the candidate or the job.'),
    (HIRING, 'Work on the candidates of a job', '/recruitment/jobs',
     'Open a job, choose a step, and open a candidate. The next action is at the bottom of their panel.'),
    (with_any(P.CANDIDATES_READ), 'Find any candidate', '/recruitment/candidates', 'Search by name or the whole email address.'),
    (with_any(P.FEEDBACK_FORMS_UPDATE), 'Change the questions of feedback forms', '/recruitment/feedback-forms', 'Changes count for interviews booked later.'),
    (with_any(P.JOBS_CREATE, P.JOBS_UPDATE), 'Create a job or change its description', '/recruitment/jobs', 'Choose "Post a Job", or open a job and edit it.'),
    (with_any(P.POLICY_UPDATE, P.HOLIDAYS_CREATE, P.HOLIDAYS_UPDATE), 'Change leave rules, holidays and kinds of leave', '/leave/config', 'Only on that page, never through the assistant.'),
    (with_any(P.PEOPLE_CREATE, P.PEOPLE_UPDATE, P.PEOPLE_DELETE), 'Add people, change roles or access, or deactivate somebody', '/people', 'Only on that page, never through the assistant.'),
)


class Nothing(Schema):
    pass


@tool('How to do things in the intranet and on which page, for this person.', step='Looking up how this works', params=Nothing)
def how_to(actor, params):
    return Result({'pages': [{'to': what, 'page': href, 'how': how} for allowed, what, href, how in GUIDE if allowed(actor)]})

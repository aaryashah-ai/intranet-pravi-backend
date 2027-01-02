"""What the signed-in person has to do next in the ATS."""
from datetime import timedelta

from apps.common import permissions as P
from apps.common.authorization import has_permission
from apps.onboarding.configuration import is_on, practice
from apps.onboarding.queries import todo as onboarding
from apps.onboarding.queries.onboardings import stand_ins
from apps.people.services.common import today
from apps.recruitment.queries import todo as queries
from apps.recruitment.services.screening import end_of_today


def lines(actor):
    """Interviews of today come first, then whatever waits longest, then later interviews."""
    rows, onboards = [], is_on() and has_permission(actor, P.ONBOARDING_UPDATE)
    if has_permission(actor, P.CANDIDATES_UPDATE):
        starts = onboards and has_permission(actor, P.PEOPLE_CREATE) and has_permission(actor, P.ONBOARDING_CREATE)
        rows += queries.for_hr(actor.id, end_of_today(), today(), starts_onboarding=starts)
        rows += onboarding.to_start(actor.id, queries.OWNED) if starts else []
    if onboards:
        rows += onboarding.lines(actor.id, actor.id in stand_ins(), practice(), today())
    if has_permission(actor, P.REVIEW):
        rows += queries.to_shortlist(actor.id)
        rows += queries.to_approve(actor.id)
    if has_permission(actor, P.INTERVIEWS_CREATE):
        rows += queries.to_schedule(actor.id)
    if has_permission(actor, P.INTERVIEW):
        rows += queries.interviews(actor.id, end_of_today() + timedelta(days=7))
    if actor.role == 'super_admin':
        rows += queries.skip_requests(actor.id)
    if has_permission(actor, P.JOBS_UPDATE):
        rows += queries.postings(actor.id)

    def order(row):
        if row['kind'] != 'interview':
            return 1, row['since']
        return (0 if row['since'] <= end_of_today() else 2), row['since']
    return sorted(rows, key=order)

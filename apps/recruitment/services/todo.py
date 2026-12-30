"""What the signed-in person has to do next in the ATS."""
from datetime import timedelta

from apps.common.authorization import has_permission
from apps.people.services.common import today
from apps.recruitment.queries import todo as queries
from apps.recruitment.services.screening import end_of_today


def lines(actor):
    """Interviews of today come first, then whatever waits longest, then later interviews."""
    rows = []
    if has_permission(actor, 'candidates.manage'):
        rows += queries.for_hr(actor.id, end_of_today(), today())
    if has_permission(actor, 'reviews.do'):
        rows += queries.to_shortlist(actor.id)
        rows += queries.to_approve(actor.id)
    if has_permission(actor, 'interviews.schedule'):
        rows += queries.to_schedule(actor.id)
    if has_permission(actor, 'interviews.take'):
        rows += queries.interviews(actor.id, end_of_today() + timedelta(days=7))
    if actor.role == 'super_admin':
        rows += queries.skip_requests(actor.id)
    if has_permission(actor, 'jobs.manage'):
        rows += queries.postings(actor.id)

    def order(row):
        if row['kind'] != 'interview':
            return 1, row['since']
        return (0 if row['since'] <= end_of_today() else 2), row['since']
    return sorted(rows, key=order)

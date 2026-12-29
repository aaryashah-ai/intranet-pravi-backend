"""Counts of work waiting for the signed-in person. Each one uses the same rule as the list it leads to."""
from apps.common.authorization import has_permission
from apps.recruitment.queries import interviews, jobs, screening, workflow
from apps.recruitment.services.screening import end_of_today


def counts(actor):
    """A count is None when the person cannot do that work, so the page can leave it out."""
    # The same people who may log a call: see log_call.
    calls = actor.role == 'hr' and has_permission(actor, 'calls.log') and has_permission(actor, 'pay.view')
    return {
        'reviews': workflow.review_page(actor, 'pending', 0, 0)['total'] if has_permission(actor, 'reviews.do') else None,
        'calls': screening.count_to_call(actor) if calls else None,
        'callbacks': screening.callbacks(actor, end_of_today(), 0, 0)['total'] if calls else None,
        'feedback': len(interviews.reminder_rows(actor.id)) if has_permission(actor, 'interviews.take') else None,
        'feedback_skips': interviews.count_pending_skips() if actor.role == 'super_admin' else None,
        'channels_to_post': jobs.channels_to_post(0, 0)['total'] if has_permission(actor, 'jobs.manage') else None,
    }

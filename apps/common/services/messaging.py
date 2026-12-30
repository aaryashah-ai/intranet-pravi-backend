"""Transactional queuing only. apps/common/services/delivery.py sends the queued messages."""
from django.conf import settings

from apps.common.queries import messaging as queries


def web_address(path):
    """Return the full address of a page, or only its path when the site address is not set."""
    return settings.SITE_URL + path


def staff_alert(*, key, recipient, application_id, title, actor_id=None, review_id=None, email=True):
    link = f'/recruitment/applications/{application_id}'
    # Message text is fixed by the workflow, never call notes, feedback or a resume.
    queries.notify(dedupe_key=key + ':portal', user_id=recipient['user_id'],
                   kind='recruitment', title=title, link=link)
    if not email:
        return None
    return queries.enqueue(dedupe_key=key + ':email', application_id=application_id,
        created_by=actor_id, channel='email', to_email=recipient['email'], subject=title,
        body=f'{title}. Open the recruitment portal to review the task.',
        data={'application_id': str(application_id), 'link': link, **({'review_id': str(review_id)} if review_id else {})})

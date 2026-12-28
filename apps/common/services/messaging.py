"""Transactional queuing only. Transport workers are a separate integration phase."""
from apps.common.queries import messaging as queries


def staff_alert(*, key, recipient, application_id, title, actor_id=None, review_id=None):
    link = f'/recruitment/applications/{application_id}'
    # Message text is fixed by the workflow, never call notes, feedback or a resume.
    queries.notify(dedupe_key=key + ':portal', user_id=recipient['user_id'],
                   kind='recruitment', title=title, link=link)
    return queries.enqueue(dedupe_key=key + ':email', application_id=application_id,
        created_by=actor_id, channel='email', to_email=recipient['email'], subject=title,
        body=f'{title}. Open the recruitment portal to review the task.',
        data={'application_id': str(application_id), **({'review_id': str(review_id)} if review_id else {})})

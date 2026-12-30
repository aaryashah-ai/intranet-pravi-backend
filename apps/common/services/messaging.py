"""Transactional queuing only. apps/common/services/delivery.py sends the queued messages."""
from zoneinfo import ZoneInfo

from django.conf import settings

from apps.common.queries import messaging as queries

LOCAL = ZoneInfo('Asia/Kolkata')


def web_address(path):
    """Return the full address of a page, or only its path when the site address is not set."""
    return settings.SITE_URL + path


def with_facts(title, facts):
    known = [fact for fact in facts if fact]
    return f"{title}: {', '.join(known)}" if known else title


def staff_alert(*, key, recipient, application_id, title, actor_id=None, review_id=None, round=None, when=None, email=True):
    """Tell one member of staff what happened, for which job and, with an interview, in which round and when.

    The portal shows the candidate's name to people who may see them, so the notification does not store it.
    The email names them. It is cleared together with the candidate's details, because it has the application.
    With email=False only the portal tells them.
    """
    link = f'/recruitment/applications/{application_id}'
    about = queries.about_application(application_id) or {'full_name': None, 'job_title': None}
    at = f'{when.astimezone(LOCAL):%d %b at %H:%M}'.lstrip('0') if when else None
    # Message text is fixed by the workflow, never call notes, feedback or a resume.
    facts = [about['job_title'], round and f'round {round}', at]
    queries.notify(dedupe_key=key + ':portal', user_id=recipient['user_id'],
                   kind='recruitment', title=with_facts(title, facts), link=link)
    if not email:
        return None
    details = [(label, value) for label, value in (('Candidate', about['full_name']), ('Job', about['job_title']),
               ('Round', round and str(round)), ('When', at and f'{at} (IST)')) if value]
    return queries.enqueue(dedupe_key=key + ':email', application_id=application_id,
        created_by=actor_id, channel='email', to_email=recipient['email'],
        subject=with_facts(title, [about['full_name'], *facts]), body=f'{title}.',
        data={'application_id': str(application_id), 'link': link, 'details': details,
              **({'review_id': str(review_id)} if review_id else {})})

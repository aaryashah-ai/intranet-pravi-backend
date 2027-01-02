from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.utils import timezone
from ninja.errors import HttpError

from apps.common.phone import WRONG as WRONG_PHONE, indian_mobile
from apps.common.services.audit import record_event
from apps.people.services.common import found, write_transaction
from apps.recruitment.services import protection
from apps.recruitment.services.uploads import inspect_resume
from apps.recruitment.queries import intake as queries

ACCEPTED = {'detail': 'Application received. If you already applied for this job, your existing application is retained.'}


def apply(slug, payload, upload):
    protection.configuration()
    if payload.consent_version != settings.RECRUITMENT_CONSENT_VERSION:
        raise HttpError(400, 'Read and accept the current consent notice')
    try:
        validate_email(payload.email)
    except ValidationError as exc:
        raise HttpError(400, 'Enter a valid email address') from exc
    if (number := indian_mobile(payload.phone)) is None:
        raise HttpError(400, WRONG_PHONE)
    payload = payload.model_copy(update={'phone': number})
    protection.verify_bot(payload.bot_token)
    file_name, mime_type, content = inspect_resume(upload)
    persist(slug, payload, file_name, mime_type, content)
    # Identical response for new and repeated submissions, with no candidate IDs or lookup API.
    return ACCEPTED


@write_transaction
def persist(slug, payload, file_name, mime_type, content):
    notice = queries.notice(payload.consent_version, settings.RECRUITMENT_CONSENT_TEXT)
    if notice['notice_text'] != settings.RECRUITMENT_CONSENT_TEXT:
        raise HttpError(503, 'The consent notice changed without a new version')
    job = found(queries.lock_job(slug), 'Job')
    if job['status'] != 'open' or not job['is_active']:
        raise HttpError(404, 'Job is not accepting applications')
    channel = queries.channel(job['id'], payload.tracking_code)
    if channel is None or channel['status'] != 'live':
        raise HttpError(404, 'Application link is unavailable')
    now = timezone.now()
    try:
        delete_after = now.date().replace(year=now.year + 3)
    except ValueError:  # February 29 -> February 28, three calendar years later.
        delete_after = now.date().replace(year=now.year + 3, day=28)
    candidate = queries.find_or_create_candidate(payload, now, delete_after)
    application = queries.create_application(candidate['id'], job['id'], channel['platform'])
    if application is None:
        return
    application_id = application['id']
    # Public requests cannot overwrite an existing candidate's profile or previous consent.
    queries.save_material(application_id, now, payload.consent_version, file_name, mime_type, content)
    record_event(actor_id=None, action='applications.received', entity='applications', entity_id=application_id,
                 old_value={}, new_value={'source': 'public', 'job_id': str(job['id']), 'channel': channel['platform'], 'step': 'applied'})

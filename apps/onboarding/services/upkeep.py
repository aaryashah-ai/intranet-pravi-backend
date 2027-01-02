"""Reminders, and deleting what is not needed any more."""
import logging
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from apps.common.queries.messaging import notify
from apps.common.services.audit import audited_transaction
from apps.onboarding.configuration import live
from apps.onboarding.integrations import storage
from apps.onboarding.queries import files, onboardings as queries
from apps.onboarding.services import emails
from apps.onboarding.services.common import audit
from apps.onboarding.services.own import clear
from apps.people.services.common import today
from apps.recruitment.integrations.http import ProviderError

logger = logging.getLogger(__name__)
KEEP_DAYS = 30
ORPHAN_AGE = timedelta(days=1)


def remind():
    """Three days before the forms are due, on the day, and then every three days, five times at most. Promised documents once, on their day."""
    if not live():
        return 0
    for row in queries.promised(today()):
        notify(dedupe_key=f"onboarding:{row['id']}:promised:{row['later_on']}", user_id=row['user_id'], kind='onboarding',
               title=f"Please upload this document: {row['label']}", link=emails.PROFILE)
    count = 0
    for onboarding_id in queries.to_remind(today()):
        with transaction.atomic():
            person = queries.get(onboarding_id, lock=True)
            if person['status'] in emails.FORM_OPEN and person['reminded_on'] != today():
                emails.queue(person, 'reminder')
                queries.update(onboarding_id, reminders=person['reminders'] + 1, reminded_on=today())
                count += 1
    return count


@audited_transaction
def count_joined():
    """The morning after the joining date of somebody HR has verified, they have joined. Until then HR can still say they did not."""
    count = 0
    for row in queries.due_to_join(today()):
        if queries.count_as_joined(row['application_id'], today()):
            audit(None, 'joined', row['id'])
            count += 1
    return count


def clean_up():
    """Return how many people were cleared and how many files were deleted."""
    now = timezone.now()
    people = files.to_clear(now - timedelta(days=KEEP_DAYS))
    for onboarding_id in people:
        clear(onboarding_id)
    queries.forget_old_passwords()
    deleted = 0
    # Files that were replaced or refused, and those of the people above.
    for row in files.removed(now):
        deleted += delete(row['storage_key'], row['id'])
    # Saved in S3, but the database never heard of it.
    keys = storage.saved_before(now - ORPHAN_AGE)
    for place in range(0, len(keys), 500):
        batch = keys[place:place + 500]
        for key in set(batch) - files.known(batch):
            deleted += delete(key)
    return len(people), deleted


def delete(key, file_id=None):
    try:
        storage.delete(key)
    except ProviderError as exc:
        logger.error('A document could not be deleted: %s', exc.code)
        return 0
    if file_id:
        files.forget(file_id)
    return 1

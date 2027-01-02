"""Retention jobs. Audit events hold IDs and counts only."""
from django.db import transaction

from apps.common.queries import messaging
from apps.common.services.audit import audited_transaction, record_event
from apps.people.services.common import today
from apps.recruitment.queries import retention as queries


@audited_transaction
def anonymize_candidate(candidate_id):
    # Checked again under the lock, in case the candidate applied again since they were listed.
    if not queries.lock_eligible(candidate_id):
        return False
    counts = queries.anonymize(candidate_id)
    record_event(actor_id=None, action='candidate.anonymized', entity='candidates', entity_id=candidate_id,
                 old_value={}, new_value=counts)
    return True


@transaction.atomic
def remind_review():
    """Tell each HR person once a month that candidates are past their review date."""
    total = queries.review_page(0, 0)['total']
    if not total:
        return 0
    title = f'{total} candidate{"s are" if total != 1 else " is"} past the review date'
    link = '/recruitment/candidates?stage=not-selected'
    count = 0
    for person in queries.reviewers():
        key = f"retention:{today():%Y-%m}:{person['user_id']}"
        messaging.notify(dedupe_key=key + ':portal', user_id=person['user_id'], kind='recruitment', title=title, link=link)
        count += messaging.enqueue(
            dedupe_key=key + ':email', application_id=None, created_by=None, channel='email', to_email=person['email'],
            subject=title, body=f'{title}. Review the list in the recruitment portal.', data={'link': link}) is not None
    return count

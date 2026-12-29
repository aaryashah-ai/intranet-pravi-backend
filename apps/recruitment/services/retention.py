"""Retention jobs. Audit events hold IDs and counts only."""
from apps.common.services.audit import audited_transaction, record_event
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

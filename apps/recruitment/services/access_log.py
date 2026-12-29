"""Record which candidate records a super admin opens. They can see every candidate, so each view is kept."""
from apps.common.services.audit import record_event


def record_open(actor, application_id, view):
    # Runs before the response is sent: if the event cannot be saved, the record is not shown.
    if actor.role == 'super_admin':
        record_event(actor_id=actor.id, action='candidate.opened', entity='applications', entity_id=application_id,
                     old_value={}, new_value={'view': view})

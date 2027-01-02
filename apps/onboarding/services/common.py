"""What every service of onboarding needs."""
from ninja.errors import HttpError

from apps.common import permissions as P
from apps.common.authorization import require_permission
from apps.common.services.actors import current_actor
from apps.common.services.audit import record_event
from apps.onboarding.configuration import require_on
from apps.onboarding.queries import onboardings as queries
from apps.people.services.common import found

OPEN = ('creating', 'needs_help', 'sent', 'to_verify', 'sent_back')


def allowed(actor, permission=P.ONBOARDING_READ):
    require_on()
    actor = current_actor(actor)
    require_permission(actor, permission)
    return actor


def audit(actor_id, action, onboarding_id, **values):
    record_event(actor_id=actor_id, action=f'onboarding.{action}', entity='onboardings', entity_id=onboarding_id, old_value={},
                 new_value={key: str(value) if value is not None else None for key, value in values.items()})


def locked(onboarding_id, *states, actor=None):
    """With an actor: whoever works on somebody whose HR person left is in charge from now on."""
    person = found(queries.get(onboarding_id, lock=True), 'New joiner')
    if states and person['status'] not in states:
        raise HttpError(409, 'Somebody already moved this on; refresh the page')
    if actor is not None and not person['hr_in_charge']:
        queries.update(onboarding_id, hr_id=actor.id)
        audit(actor.id, 'taken_over', onboarding_id)
        person = queries.get(onboarding_id)
    return person

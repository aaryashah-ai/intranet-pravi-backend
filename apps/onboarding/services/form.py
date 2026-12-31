"""The questions of the two forms, which HR edits. What was already sent keeps the questions it had."""
from ninja.errors import HttpError

from apps.onboarding.queries import questions as queries
from apps.onboarding.services.common import allowed
from apps.common.services.audit import record_event
from apps.people.services.common import write_transaction

# The employee record needs these.
ALWAYS = {'name', 'date_of_birth', 'phone', 'address', 'emergency_contact_name', 'emergency_contact_phone'}


def questions(actor):
    allowed(actor)
    return queries.active()


@write_transaction
def save(actor, rows):
    actor = allowed(actor)
    old = {row['id']: row for row in queries.active()}
    given = [row['id'] for row in rows if row['id'] is not None]
    if len(set(given)) != len(given) or not set(given) <= old.keys():
        raise HttpError(409, 'Somebody changed the form in the meantime; reload the page')
    kept = {old[key]['fills'] for key in given}
    if missing := [row['label'] for row in old.values() if row['fills'] and row['fills'] not in kept and row['fills'] in ALWAYS]:
        raise HttpError(400, f"The employee record needs {', '.join(missing)}")
    for place, row in enumerate(sorted(rows, key=lambda item: item['section'] == 'documents'), 1):
        before = old.get(row['id'])
        if before and before['fills']:
            # These answers go into fields of the employee record, so their kind is fixed.
            row = {**row, 'section': before['section'], 'kind': before['kind'], 'choices': before['choices'], 'audience': 'everyone',
                   'is_required': row['is_required'] or before['fills'] in ALWAYS}
        elif before and before['kind'] != row['kind']:
            raise HttpError(400, 'Remove the question and add a new one to change its kind')
        if row['kind'] == 'file' and row['section'] != 'documents':
            raise HttpError(400, 'Files belong to the Documents form')
        if row['kind'] == 'choice' and len(set(row['choices'])) < 2:
            raise HttpError(400, f"{row['label']}: give at least two different choices")
        if row['kind'] != 'file':
            row = {**row, 'may_come_later': False, 'max_files': 1}
        if row['kind'] != 'choice':
            row = {**row, 'choices': []}
        queries.save(row, place * 10, actor.id)
    queries.retire([key for key in old if key not in given], actor.id)
    record_event(actor_id=actor.id, action='onboarding.form_changed', entity='onboarding_questions', entity_id=actor.id, old_value={},
                 new_value={'questions': len(rows)})
    return queries.active()

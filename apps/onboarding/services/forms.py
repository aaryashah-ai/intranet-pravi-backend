"""The form templates, which HR edits, and the forms of one new joiner. What was already sent keeps the questions it had."""
import re
from typing import get_args

from ninja.errors import HttpError

from apps.onboarding.configuration import require_on
from apps.common.services.actors import current_actor
from apps.common.authorization import has_permission
from apps.common import permissions as P
from apps.common.services.audit import record_event
from apps.onboarding.queries import forms as queries
from apps.onboarding.services.common import allowed
from apps.people.api.schemas import BloodGroup, Relation
from apps.people.services.common import found, write_transaction

# Answers to these go into the employee record, so the field decides the kind. The name of the question says which field it is.
RECORD = {
    'name': ('text', 'name', 'full name'),
    'phone': ('phone', 'phone', 'phone number', 'mobile', 'mobile number', 'contact number'),
    'date_of_birth': ('date', 'date of birth', 'birth date', 'birthday', 'dob'),
    'address': ('long_text', 'address', 'home address', 'current address', 'residential address'),
    'emergency_contact_name': ('text', 'emergency contact', 'emergency contact name', 'emergency contact person'),
    'emergency_contact_relation': ('choice', 'relation with emergency contact', 'emergency contact relation', 'emergency contact relationship',
                                   'relationship with emergency contact'),
    'emergency_contact_phone': ('phone', 'emergency contact number', 'emergency contact phone', 'emergency number', 'emergency phone'),
    'blood_group': ('choice', 'blood group', 'blood type'),
    'wedding_date': ('date', 'wedding anniversary', 'wedding date', 'wedding day'),
}
CHOICES = {'blood_group': list(get_args(BloodGroup)), 'emergency_contact_relation': list(get_args(Relation))}
FIELD_OF = {name: field for field, (_, *names) in RECORD.items() for name in names}
CHANGED = 'Somebody changed the form in the meantime; reload the page'


def templates(actor):
    """Whoever starts somebody chooses from them, so that needs no access to change them."""
    actor = current_actor(actor)
    require_on()
    if not any(has_permission(actor, key) for key in (P.ONBOARDING_FORMS_READ, P.ONBOARDING_CREATE)):
        raise HttpError(403, "Permission denied")
    return queries.active()


@write_transaction
def save(actor, form_id, *, name, is_default, questions):
    """A new template without form_id. Returns the template as it is saved."""
    actor = allowed(actor, P.ONBOARDING_FORMS_UPDATE if form_id else P.ONBOARDING_FORMS_CREATE)
    old = {row['id']: row for row in found(queries.get(form_id), 'Form')['questions']} if form_id else {}
    rows = prepared(questions, old)
    if queries.name_is_used(name, form_id):
        raise HttpError(409, f'There is already a form called {name}')
    if form_id:
        queries.update(form_id, name, is_default, actor.id)
    else:
        form_id = queries.create(name, is_default, actor.id)
    # First, so that a question can take over the field of another one.
    queries.retire_questions(list(old.keys() - {row['id'] for row in rows}), actor.id)
    queries.free_fields([row['id'] for row in rows if row['id'] and row['fills'] != old[row['id']]['fills']])
    for place, row in enumerate(rows, 1):
        queries.save_question(form_id, row, place * 10, actor.id)
    audit(actor, 'form_changed', form_id, name=name, questions=len(rows))
    return queries.get(form_id)


def prepared(questions, old):
    """The questions as they are saved. old are the saved ones of this form, by id."""
    given = [row['id'] for row in questions if row['id'] is not None]
    if len(set(given)) != len(given) or not set(given) <= old.keys():
        raise HttpError(409, CHANGED)
    fields = {}
    # A field goes to the question that has it already, and after that to the first one that asks for it.
    for place, row in sorted(enumerate(questions), key=lambda pair: pair[1]['id'] is None):
        field = field_of(row, old.get(row['id']))
        if field and field not in fields.values():
            fields[place] = field
    return [checked({**row, 'fills': fields.get(place)}, old.get(row['id'])) for place, row in enumerate(questions)]


def field_of(row, before):
    """The field of the employee record that this question asks for. Renamed to something else, it stops going there."""
    if row['kind'] == 'file':
        return None
    if before and before['label'] == row['label']:
        return before['fills']
    # "Full name (as in the passport)" asks for the name too.
    field = FIELD_OF.get(' '.join(re.sub(r'\(.*?\)|[^a-z]', ' ', row['label'].lower()).split()))
    # The kind of a saved question never changes. A new one that was left at short text gets the right one.
    if field and (row['kind'] == RECORD[field][0] or (row['kind'] == 'text' and not before)):
        return field
    return None if before else row['fills']


def checked(row, before):
    if before and before['kind'] != row['kind']:
        raise HttpError(400, 'Remove the question and add a new one to change its kind')
    if row['fills']:
        row = {**row, 'kind': RECORD[row['fills']][0], 'choices': CHOICES.get(row['fills'], [])}
    if row['kind'] == 'choice' and len(set(row['choices'])) < 2:
        raise HttpError(400, f"{row['label']}: give at least two different choices")
    if row['kind'] != 'file':
        row = {**row, 'may_come_later': False, 'max_files': 1}
    return row if row['kind'] == 'choice' else {**row, 'choices': []}


@write_transaction
def remove(actor, form_id):
    """Nobody new gets it. Whoever has it already keeps it."""
    actor = allowed(actor, P.ONBOARDING_FORMS_DELETE)
    form = found(queries.get(form_id), 'Form')
    queries.retire(form_id, actor.id)
    audit(actor, 'form_removed', form_id, name=form['name'])


def chosen(actor, given):
    """The forms of one new joiner, in the order in which HR added them. One with its own questions leaves the template as it is."""
    ids = [form['id'] for form in given if form['id']]
    templates = {form['id']: form for form in queries.active(ids)}
    if len(set(ids)) != len(ids) or templates.keys() != set(ids):
        raise HttpError(409, 'One of the forms was removed in the meantime; choose the forms again')
    forms = [templates[form['id']] if form['questions'] is None else own_form(actor, form, templates.get(form['id'])) for form in given]
    if len({form['name'].lower() for form in forms}) != len(forms):
        raise HttpError(400, 'Two of the forms have the same name')
    return forms


def own_form(actor, form, template):
    """Kept as a form that is in no list, because the answers point to its questions."""
    rows = prepared(form['questions'], {row['id']: row for row in template['questions']} if template else {})
    form_id = queries.create(form['name'], False, actor.id, is_active=False)
    return {'name': form['name'], 'questions': [
        {**row, 'id': queries.save_question(form_id, {**row, 'id': None}, place * 10, actor.id)} for place, row in enumerate(rows, 1)]}


def audit(actor, action, form_id, **values):
    record_event(actor_id=actor.id, action=f'onboarding.{action}', entity='onboarding_forms', entity_id=form_id, old_value={}, new_value=values)

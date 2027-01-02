import re
from ninja.errors import HttpError
from apps.common import permissions as P
from apps.common.authorization import has_permission, require_permission
from apps.common.queries.messaging import enqueue
from apps.common.services.audit import record_event
from apps.common.services.actors import current_actor
from apps.common.services.formatting import as_plain
from apps.people.services.common import found, nonnull, write_transaction
from apps.recruitment.queries import applications, templates as queries, workflow
from apps.recruitment.services.commands import once

TOKEN = re.compile(r'{{\s*([a-z][a-z0-9_]{0,39})\s*}}')
# Filled in for each candidate. HR types the value of every other name when they send the email.
KNOWN = ('candidate_name', 'first_name', 'job_title', 'department', 'job_location', 'sender_name')
# Emails about a step: the step, the kind of template, and the answer at any other step.
KINDS = {
    'rejection': ('rejected', 'candidate_rejection', 'Only rejected applications can receive a rejection email'),
    'on_hold': ('on_hold', 'candidate_on_hold', 'Only applications on hold can receive an on-hold email'),
}


def validate_text(subject, body):
    if '\n' in subject or '\r' in subject:
        raise HttpError(400, 'Email subjects cannot contain newlines')
    for text in (subject, body):
        remainder = TOKEN.sub('', text)
        if '{' in remainder or '}' in remainder:
            raise HttpError(400, 'Write a variable like {{joining_date}}, with small letters, numbers and _ only')


def values_for(actor, application, subject, body, given):
    """The value of each variable in one email. Nothing leaves with a variable still open."""
    if known := sorted(set(given) & set(KNOWN)):
        raise HttpError(400, f"These are filled in automatically: {', '.join(known)}")
    values = {
        'candidate_name': application['full_name'], 'first_name': (application['full_name'].split() or [''])[0],
        'job_title': application['job_title'], 'department': application['department_name'],
        'job_location': application['job_location'], 'sender_name': actor.name, **given}
    used = dict.fromkeys(TOKEN.findall(subject) + TOKEN.findall(body))
    if missing := [name for name in used if not values.get(name)]:
        raise HttpError(400, f"Fill in: {', '.join(name.replace('_', ' ') for name in missing)}")
    return {name: values[name] for name in used}


def catalog(actor):
    if not (has_permission(actor, P.TEMPLATES_READ) or has_permission(actor, P.CANDIDATES_UPDATE)):
        raise HttpError(403, 'Permission denied')
    return queries.page(active_only=not has_permission(actor, P.TEMPLATES_READ))


def audit(actor, template_id, changes):
    record_event(actor_id=actor.id, action='email_templates.changed', entity='email_templates', entity_id=template_id,
                 old_value={}, new_value={'changed_fields': sorted(changes)})


@write_transaction
def create(actor, values):
    actor = current_actor(actor)
    require_permission(actor, P.TEMPLATES_CREATE)
    validate_text(values['subject'], values['body'])
    result = queries.create(values, actor.id)
    audit(actor, result['id'], values)
    return result


@write_transaction
def patch(actor, template_id, changes):
    actor = current_actor(actor)
    require_permission(actor, P.TEMPLATES_READ)
    nonnull(changes, ('name', 'subject', 'body', 'is_active'))
    old = found(queries.get(template_id), 'Template')
    # Switching a template off, and on again, is removing it. Everything else is changing it.
    switching = 'is_active' in changes and changes['is_active'] != old['is_active']
    if switching:
        require_permission(actor, P.TEMPLATES_DELETE)
    if not switching or any(key != 'is_active' and value != old.get(key) for key, value in changes.items()):
        require_permission(actor, P.TEMPLATES_UPDATE)
    values = {**old, **changes}
    validate_text(values['subject'], values['body'])
    changed = [key for key in changes if changes[key] != old[key]]
    if changed:
        queries.update(template_id, values, actor.id)
        audit(actor, template_id, changed)
    return queries.get(template_id)


def active_template(template_id, kind):
    template = found(queries.get(template_id), 'Template')
    if not template['is_active'] or not template['key'].startswith(kind):
        raise HttpError(400, 'Choose an active template of the right kind')
    return template


def send(actor, application, key, subject, body, template_id=None, given=None):
    """Fill in the variables and queue one email to a candidate. The body has formatting, the subject does not.

    An answer from the candidate goes to whoever sent the email, not to the address the intranet sends from.
    """
    validate_text(subject, body)
    values = values_for(actor, application, subject, body, given or {})
    subject = TOKEN.sub(lambda match: values[match.group(1)], subject)
    body = TOKEN.sub(lambda match: as_plain(values[match.group(1)]), body)
    if '\n' in subject or '\r' in subject:
        raise HttpError(400, 'Rendered email subject contains a newline')
    return enqueue(dedupe_key=key, application_id=application['id'], created_by=actor.id, channel='email',
                   to_email=application['email'], subject=subject, body=body, template_id=template_id,
                   reply_to=actor.email, data={**values, 'formatted': True})


@write_transaction
def queue_rejection(actor, application_id, payload):
    return _queue('rejection', actor, application_id, payload)


@write_transaction
def queue_on_hold(actor, application_id, payload):
    return _queue('on_hold', actor, application_id, payload)


def _queue(kind, actor, application_id, payload):
    step, template_kind, only_for = KINDS[kind]
    actor = current_actor(actor)
    require_permission(actor, P.CANDIDATES_UPDATE)
    application = found(applications.get(actor, application_id), 'Application')
    locked = workflow.lock_application(application_id)
    def run():
        if locked['step'] != step:
            raise HttpError(409, only_for)
        episode = found(queries.step_episode(application_id, step), 'Step history')
        key = f"{kind}:{application_id}:{episode['id']}"
        existing = queries.outbox_by_key(key)
        if existing:
            return {'message_id': str(existing['id'])}
        if application['email'] is None:
            raise HttpError(409, 'This candidate has been anonymized')
        template = active_template(payload.template_id, template_kind)
        result = send(actor, application, key, template['subject'], template['body'], template['id'], payload.values)
        record_event(actor_id=actor.id, action=f'{kind}_email.queued', entity='applications', entity_id=application_id,
                     old_value={}, new_value={'outbox_id': str(result['id']), 'template_id': str(template['id'])})
        return {'message_id': str(result['id'])}
    result = once(actor, f'{kind}:{application_id}', payload.request_id, payload.model_dump(), run, application_id)
    return queries.message(result['message_id'], application_id)

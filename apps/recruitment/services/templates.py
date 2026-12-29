import re
from ninja.errors import HttpError
from apps.common.authorization import has_permission, require_permission
from apps.common.queries.messaging import enqueue
from apps.common.services.audit import record_event
from apps.common.services.actors import current_actor
from apps.people.services.common import found, nonnull, write_transaction
from apps.recruitment.queries import applications, templates as queries, workflow
from apps.recruitment.services.commands import once

TOKEN = re.compile(r'{{\s*([a-z_]+)\s*}}')
ALLOWED = {'candidate_name', 'job_title'}
# kind of email: the stage it is about, the templates it may use, its name, and what is said at any other stage
KINDS = {
    'rejection': ('rejected', re.compile(r'candidate_rejection(_[a-z0-9]+)*'), 'rejection',
                  'Only rejected applications can receive a rejection email'),
    'on_hold': ('on_hold', re.compile(r'candidate_on_hold(_[a-z0-9]+)*'), 'on-hold',
                'Only applications on hold can receive an on-hold email'),
}


def validate_text(subject, body):
    if '\n' in subject or '\r' in subject:
        raise HttpError(400, 'Email subjects cannot contain newlines')
    for text in (subject, body):
        fields = set(TOKEN.findall(text))
        remainder = TOKEN.sub('', text)
        if fields - ALLOWED or '{' in remainder or '}' in remainder:
            raise HttpError(400, 'Only candidate_name and job_title placeholders are allowed')


def catalog(actor):
    if not (has_permission(actor, 'templates.edit') or has_permission(actor, 'candidates.manage')):
        raise HttpError(403, 'Permission denied')
    return queries.page(active_only=not has_permission(actor, 'templates.edit'))


def audit(actor, template_id, changes):
    record_event(actor_id=actor.id, action='email_templates.changed', entity='email_templates', entity_id=template_id,
                 old_value={}, new_value={'changed_fields': sorted(changes)})


@write_transaction
def create(actor, values):
    actor = current_actor(actor)
    require_permission(actor, 'templates.edit')
    validate_text(values['subject'], values['body'])
    result = queries.create(values, actor.id)
    audit(actor, result['id'], values)
    return result


@write_transaction
def patch(actor, template_id, changes):
    actor = current_actor(actor)
    require_permission(actor, 'templates.edit')
    nonnull(changes, ('name', 'subject', 'body', 'is_active'))
    old = found(queries.get(template_id), 'Template')
    values = {**old, **changes}
    validate_text(values['subject'], values['body'])
    changed = [key for key in changes if changes[key] != old[key]]
    if changed:
        queries.update(template_id, values, actor.id)
        audit(actor, template_id, changed)
    return queries.get(template_id)


@write_transaction
def queue_rejection(actor, application_id, payload):
    return _queue('rejection', actor, application_id, payload)


@write_transaction
def queue_on_hold(actor, application_id, payload):
    return _queue('on_hold', actor, application_id, payload)


def _queue(kind, actor, application_id, payload):
    stage, keys, label, wrong_stage = KINDS[kind]
    actor = current_actor(actor)
    require_permission(actor, 'candidates.manage')
    application = found(applications.get(actor, application_id), 'Application')
    locked = workflow.lock_application(application_id)
    def run():
        if locked['stage'] != stage:
            raise HttpError(409, wrong_stage)
        episode = found(queries.stage_episode(application_id, stage), 'Stage history')
        key = f"{kind}:{application_id}:{episode['id']}"
        existing = queries.outbox_by_key(key)
        if existing:
            return {'message_id': str(existing['id'])}
        if application['email'] is None:
            raise HttpError(409, 'This candidate has been anonymized')
        template = found(queries.get(payload.template_id), 'Template')
        if not template['is_active'] or not keys.fullmatch(template['key']):
            raise HttpError(400, f'Choose an active {label} template')
        validate_text(template['subject'], template['body'])
        values = {'candidate_name': application['full_name'], 'job_title': application['job_title']}
        subject = TOKEN.sub(lambda match: values[match.group(1)], template['subject'])
        body = TOKEN.sub(lambda match: values[match.group(1)], template['body'])
        if '\n' in subject or '\r' in subject:
            raise HttpError(400, 'Rendered email subject contains a newline')
        result = enqueue(dedupe_key=key, application_id=application_id, created_by=actor.id, channel='email',
                         to_email=application['email'], subject=subject, body=body, template_id=template['id'], data=values)
        record_event(actor_id=actor.id, action=f'{kind}_email.queued', entity='applications', entity_id=application_id,
                     old_value={}, new_value={'outbox_id': str(result['id']), 'template_id': str(template['id'])})
        return {'message_id': str(result['id'])}
    result = once(actor, f'{kind}:{application_id}', payload.request_id, payload.model_dump(), run, application_id)
    return queries.message(result['message_id'], application_id)

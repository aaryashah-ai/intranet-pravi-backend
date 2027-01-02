"""From the offer call to the joining date."""
from ninja.errors import HttpError

from apps.common import permissions as P
from apps.common.authorization import require_permission
from apps.common.services.actors import current_actor
from apps.onboarding.services import joiners as onboarding
from apps.people.services.common import found, today, write_transaction
from apps.recruitment.queries import applications, offers as queries, templates as messages, workflow
from apps.recruitment.services.commands import once
from apps.recruitment.services.templates import active_template, send
from apps.recruitment.services.workflow import audit, transition


def start(actor, application_id, permission):
    actor = current_actor(actor)
    require_permission(actor, permission)
    return actor, found(workflow.lock_application(application_id), 'Application')


def at(application, *steps):
    if application['step'] not in steps:
        raise HttpError(409, 'Someone already moved this candidate; refresh the page')


@write_transaction
def log_call(actor, application_id, payload):
    actor, application = start(actor, application_id, P.OFFERS_CREATE)

    def run():
        # Once they were told, only "they say no after all" is left to record.
        at(application, 'call_pending', *(['called'] if payload.outcome == 'declined' else []))
        call_id = queries.add_call(application_id, actor.id, payload.outcome)
        audit(actor.id, 'offers.called', application_id, call_id=call_id, outcome=payload.outcome)
        target = {'communicated': 'called', 'declined': 'offer_rejected'}.get(payload.outcome)
        if target:
            transition(application, target, actor.id, payload.reason)
        return {'step': application['step']}
    return once(actor, f'offer.call:{application_id}', payload.request_id, payload.model_dump(), run, application_id)


@write_transaction
def send_email(actor, application_id, payload):
    """Queue the offer email. It can be sent again only while the last one failed."""
    actor, application = start(actor, application_id, P.OFFERS_CREATE)

    def run():
        at(application, 'called', 'offer_sent')
        last = queries.last_email(application_id)
        if application['step'] == 'offer_sent' and last and last['status'] != 'failed':
            raise HttpError(409, 'The offer email was already sent')
        person = found(applications.get(actor, application_id), 'Application')
        if person['email'] is None:
            raise HttpError(409, 'This candidate has no email address')
        template_id = active_template(payload.template_id, 'offer')['id'] if payload.template_id else None
        key = f'offer:{application_id}:{queries.count_emails(application_id) + 1}'
        message = send(actor, person, key, payload.subject, payload.body, template_id, payload.values)
        audit(actor.id, 'offers.emailed', application_id, outbox_id=message['id'], template_id=template_id)
        if application['step'] == 'called':
            transition(application, 'offer_sent', actor.id)
        return {'message_id': str(message['id'])}
    result = once(actor, f'offer.email:{application_id}', payload.request_id, payload.model_dump(), run, application_id)
    return messages.message(result['message_id'], application_id)


@write_transaction
def record_answer(actor, application_id, payload):
    actor, application = start(actor, application_id, P.OFFERS_UPDATE)

    def run():
        at(application, 'offer_sent')
        if payload.joining_on and payload.answer != 'accepted':
            raise HttpError(400, 'Only an accepted offer has a joining date')
        transition(application, 'accepted' if payload.answer == 'accepted' else 'offer_rejected', actor.id, payload.reason)
        if payload.joining_on:
            queries.set_joining(application_id, payload.joining_on, False)
        return {'step': application['step']}
    return once(actor, f'offer.answer:{application_id}', payload.request_id, payload.model_dump(), run, application_id)


@write_transaction
def record_joining(actor, application_id, payload):
    actor, application = start(actor, application_id, P.OFFERS_UPDATE)

    def run():
        at(application, 'accepted')
        if application['joined_at']:
            raise HttpError(409, 'This person already joined')
        if payload.result == 'did_not_join':
            transition(application, 'did_not_join', actor.id, payload.reason)
            onboarding.stop_for_application(actor, application_id)
            return {'step': application['step']}
        joining_on = payload.joining_on or application['joining_on']
        if payload.result == 'joined':
            joining_on = joining_on or today()
            if joining_on > today():
                raise HttpError(400, 'The joining date is still ahead; change it first')
        elif not joining_on:
            raise HttpError(400, 'Choose a joining date')
        queries.set_joining(application_id, joining_on, payload.result == 'joined')
        audit(actor.id, 'offers.joining_updated', application_id, result=payload.result, joining_on=joining_on)
        return {'step': application['step']}
    return once(actor, f'offer.joining:{application_id}', payload.request_id, payload.model_dump(), run, application_id)

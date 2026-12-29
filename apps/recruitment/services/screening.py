from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.utils import timezone
from ninja.errors import HttpError
from apps.common.authorization import require_permission
from apps.common.services.actors import current_actor
from apps.people.services.common import found, today, write_transaction
from apps.recruitment.queries import applications, workflow
from apps.recruitment.queries import screening as queries
from apps.recruitment.services.commands import once
from apps.recruitment.services.workflow import audit, transition


def end_of_today():
    return datetime.combine(today() + timedelta(days=1), time.min, ZoneInfo('Asia/Kolkata')) - timedelta(microseconds=1)


def require_access(actor, application_id):
    require_permission(actor, 'pay.view')
    return found(applications.get(actor, application_id), 'Application')


@write_transaction
def log_call(actor, application_id, payload):
    actor = current_actor(actor)
    require_permission(actor, 'calls.log')
    if actor.role != 'hr':
        raise HttpError(403, 'Only HR accounts may log screening calls')
    require_access(actor, application_id)
    application = workflow.lock_application(application_id)
    def run():
        if application['stage'] != 'shortlisted' or not workflow.settings()['screening_call']:
            raise HttpError(409, 'Screening is not enabled for this application stage')
        if (payload.outcome == 'call_back') != (payload.callback_at is not None):
            raise HttpError(400, 'Only a call_back outcome requires a callback time')
        if payload.callback_at is not None and payload.callback_at <= timezone.now():
            raise HttpError(400, 'Callback time must be in the future')
        if (payload.outcome == 'connected') != (payload.recommendation is not None):
            raise HttpError(400, 'Only a connected call requires a recommendation')
        call_id = queries.insert(application_id, actor.id, payload.model_dump())
        target = {'proceed': 'screened', 'hold': 'on_hold', 'reject': 'rejected'}.get(payload.recommendation)
        if payload.outcome == 'not_interested':
            target = 'withdrawn'
        if target:
            transition(application, target, actor.id)
        audit(actor.id, 'screening_calls.logged', application_id, call_id=call_id, outcome=payload.outcome)
        return {'call_id': str(call_id)}
    result = once(actor, f'call:{application_id}', payload.request_id, payload.model_dump(), run, application_id)
    return queries.get(result['call_id'])

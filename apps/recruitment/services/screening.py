from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.utils import timezone
from ninja.errors import HttpError
from apps.common import permissions as P
from apps.common.authorization import require_permission
from apps.common.services.actors import current_actor
from apps.people.services.common import found, today, write_transaction
from apps.recruitment.queries import applications, workflow
from apps.recruitment.queries import screening as queries
from apps.recruitment.services.commands import once
from apps.recruitment.services.workflow import ask_approval, audit, eligible_approver, transition


def end_of_today():
    return datetime.combine(today() + timedelta(days=1), time.min, ZoneInfo('Asia/Kolkata')) - timedelta(microseconds=1)


def require_access(actor, application_id):
    require_permission(actor, P.CALLS_READ)
    return found(applications.get(actor, application_id), 'Application')


@write_transaction
def log_call(actor, application_id, payload):
    actor = current_actor(actor)
    require_permission(actor, P.CALLS_CREATE)
    if actor.role != 'hr':
        raise HttpError(403, 'Only HR accounts may log screening calls')
    require_access(actor, application_id)
    application = workflow.lock_application(application_id)
    def run():
        if application['step'] != 'screening_pending':
            raise HttpError(409, 'This candidate is not waiting for a screening call')
        if (payload.outcome == 'call_back') != (payload.callback_at is not None):
            raise HttpError(400, 'Only a call_back outcome requires a callback time')
        if payload.callback_at is not None and payload.callback_at <= timezone.now():
            raise HttpError(400, 'Callback time must be in the future')
        if (payload.outcome == 'connected') != (payload.recommendation is not None):
            raise HttpError(400, 'Only a connected call requires a recommendation')
        for total, variable in ((payload.current_pay, payload.current_pay_variable),
                                (payload.expected_pay, payload.expected_pay_variable)):
            if variable is not None and (total is None or variable > total):
                raise HttpError(400, 'Variable pay is part of the total pay and cannot be more than it')
        if payload.approver_id and payload.recommendation != 'proceed':
            raise HttpError(400, 'Choose who approves only when the candidate goes on')
        approver = eligible_approver(payload.approver_id) if payload.approver_id else None
        call_id = queries.insert(application_id, actor.id, payload.model_dump(exclude={'approver_id'}))
        target = {'proceed': 'screened', 'reject': 'rejected'}.get(payload.recommendation)
        if payload.outcome == 'not_interested':
            target = 'withdrawn'
        if target:
            transition(application, target, actor.id)
        if approver:
            ask_approval(application, approver, actor.id)
        audit(actor.id, 'screening_calls.logged', application_id, call_id=call_id, outcome=payload.outcome)
        return {'call_id': str(call_id)}
    result = once(actor, f'call:{application_id}', payload.request_id, payload.model_dump(), run, application_id)
    return queries.get(result['call_id'])

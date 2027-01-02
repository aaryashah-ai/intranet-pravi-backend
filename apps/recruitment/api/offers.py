from uuid import UUID
from ninja import Router, Status
from apps.common import permissions as P
from apps.common.authorization import require_permission
from apps.common.db.rls import with_rls
from apps.people.services.common import found
from apps.recruitment.api.workflow_schemas import (
    EmailOut, Joining, OfferAnswer, OfferCall, OfferCallOut, OfferEmail, StepOut,
)
from apps.recruitment.queries import applications, offers as queries
from apps.recruitment.services import offers

router = Router(tags=['offers'])


@router.get('/applications/{application_id}/offer-calls/', response=list[OfferCallOut])
def offer_calls(request, application_id: UUID):
    require_permission(request.auth, P.OFFERS_READ)
    found(applications.get(request.auth, application_id), 'Application')
    return queries.calls(application_id)


@router.post('/applications/{application_id}/offer-calls/', response=StepOut)
def log_offer_call(request, application_id: UUID, payload: OfferCall):
    return offers.log_call(request.auth, application_id, payload)


@router.post('/applications/{application_id}/offer-email/', response={202: EmailOut})
def send_offer_email(request, application_id: UUID, payload: OfferEmail):
    return Status(202, offers.send_email(request.auth, application_id, payload))


@router.post('/applications/{application_id}/offer-answer/', response=StepOut)
def record_answer(request, application_id: UUID, payload: OfferAnswer):
    return offers.record_answer(request.auth, application_id, payload)


@router.post('/applications/{application_id}/joining/', response=StepOut)
@with_rls
def record_joining(request, application_id: UUID, payload: Joining):
    return offers.record_joining(request.auth, application_id, payload)

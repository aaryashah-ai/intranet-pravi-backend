from uuid import UUID
from ninja import Query, Router
from pydantic import AwareDatetime
from apps.common import permissions as P
from apps.common.authorization import require_permission
from apps.people.api.schemas import Page
from apps.recruitment.api.workflow_schemas import CallInput, CallOut, LatestCall
from apps.recruitment.queries import screening as queries
from apps.recruitment.services import screening
from apps.recruitment.services.access_log import record_open

router = Router(tags=['screening calls'])


@router.post('/applications/{application_id}/calls/', response=CallOut)
def log_screening_call(request, application_id: UUID, payload: CallInput):
    return screening.log_call(request.auth, application_id, payload)


@router.get('/applications/{application_id}/calls/', response=Page[CallOut])
def screening_history(request, application_id: UUID, limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
    screening.require_access(request.auth, application_id)
    calls = queries.history(application_id, limit, offset)
    record_open(request.auth, application_id, 'calls')
    return calls


@router.get('/screening-calls/latest/', response=Page[LatestCall])
def latest_calls(request, limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0)):
    require_permission(request.auth, P.CALLS_READ)
    return queries.latest(request.auth, limit, offset)


@router.get('/screening-callbacks/', response=Page[CallOut])
def pending_callbacks(request, through: AwareDatetime | None = None,
                      limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
    require_permission(request.auth, P.CALLS_READ)
    return queries.callbacks(request.auth, through or screening.end_of_today(), limit, offset)

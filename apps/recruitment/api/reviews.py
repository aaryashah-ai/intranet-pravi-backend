from uuid import UUID
from ninja import Query, Router
from apps.common import permissions as P
from apps.common.authorization import require_permission
from apps.people.api.schemas import Page
from apps.recruitment.api.workflow_schemas import (
    ApprovalDecision, ApprovalRequest, AssignmentResult, Move, MoveResult, ReviewDecision, ReviewOut,
    ReviewSettingsOut, ReviewSettingsPatch, ReviewStatus,
    HistoryOut, ReviewJob, SelectedAssignment, StepOut,
)
from apps.recruitment.queries import workflow as queries
from apps.recruitment.services import workflow

router = Router(tags=['reviews and screening workflow'])


@router.get('/review-jobs/', response=Page[ReviewJob])
def review_job_options(request, limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
    require_permission(request.auth, P.REVIEW)
    return queries.review_jobs(limit, offset)


@router.get('/settings/recruitment/', response=ReviewSettingsOut)
def recruitment_settings(request):
    return workflow.get_settings(request.auth)


@router.patch('/settings/recruitment/', response=ReviewSettingsOut)
def update_recruitment_settings(request, payload: ReviewSettingsPatch):
    return workflow.patch_settings(request.auth, payload.model_dump(exclude_unset=True))


@router.post('/reviews/assign-selected/', response=AssignmentResult)
def assign_selected_reviews(request, payload: SelectedAssignment):
    return workflow.assign_selected(request.auth, payload)


@router.get('/reviews/mine/', response=Page[ReviewOut])
def my_reviews(request, status: ReviewStatus | None = 'pending', limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
    require_permission(request.auth, P.REVIEW)
    return queries.review_page(request.auth, status, limit, offset)


@router.post('/reviews/{review_id}/decision/', response=ReviewOut)
def decide_review(request, review_id: UUID, payload: ReviewDecision):
    return workflow.decide(request.auth, review_id, payload)


@router.post('/moves/', response=MoveResult)
def move(request, payload: Move):
    return workflow.move(request.auth, payload)


@router.post('/approvals/request/', response=MoveResult)
def request_approval(request, payload: ApprovalRequest):
    return workflow.request_approval(request.auth, payload)


@router.post('/applications/{application_id}/approval/', response=StepOut)
def decide_approval(request, application_id: UUID, payload: ApprovalDecision):
    return workflow.decide_approval(request.auth, application_id, payload)


@router.get('/applications/{application_id}/history/', response=HistoryOut)
def application_history(request, application_id: UUID):
    return workflow.get_history(request.auth, application_id)

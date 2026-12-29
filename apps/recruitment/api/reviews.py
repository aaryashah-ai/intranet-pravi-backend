from uuid import UUID
from ninja import Query, Router
from apps.common.authorization import require_permission
from apps.people.api.schemas import Page
from apps.recruitment.api.workflow_schemas import (
    AssignmentBatch, AssignmentPool, AssignmentResult, ReviewDecision, ReviewOut,
    ReviewSettingsOut, ReviewSettingsPatch, ReviewStatus, StageChange, StageResult,
    HistoryOut, ReviewJob, SelectedAssignment,
)
from apps.recruitment.queries import workflow as queries
from apps.recruitment.services import workflow

router = Router(tags=['reviews and screening workflow'])


@router.get('/review-jobs/', response=Page[ReviewJob])
def review_job_options(request, limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
    require_permission(request.auth, 'reviews.do')
    return queries.review_jobs(limit, offset)


@router.get('/settings/recruitment/', response=ReviewSettingsOut)
def recruitment_settings(request):
    return workflow.get_settings(request.auth)


@router.patch('/settings/recruitment/', response=ReviewSettingsOut)
def update_recruitment_settings(request, payload: ReviewSettingsPatch):
    return workflow.patch_settings(request.auth, payload.model_dump(exclude_unset=True))


@router.get('/reviews/pool/', response=list[AssignmentPool])
def assignment_pool(request, job_id: UUID):
    require_permission(request.auth, 'reviews.assign')
    return queries.pool(job_id)


@router.post('/reviews/assign/', response=AssignmentResult)
def assign_reviews(request, payload: AssignmentBatch):
    return workflow.assign_batch(request.auth, payload)


@router.post('/reviews/assign-selected/', response=AssignmentResult)
def assign_selected_reviews(request, payload: SelectedAssignment):
    return workflow.assign_selected(request.auth, payload)


@router.get('/reviews/mine/', response=Page[ReviewOut])
def my_reviews(request, status: ReviewStatus | None = 'pending', limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
    require_permission(request.auth, 'reviews.do')
    return queries.review_page(request.auth, status, limit, offset)


@router.post('/reviews/{review_id}/decision/', response=ReviewOut)
def decide_review(request, review_id: UUID, payload: ReviewDecision):
    return workflow.decide(request.auth, review_id, payload)


@router.post('/applications/{application_id}/stage/', response=StageResult)
def change_stage(request, application_id: UUID, payload: StageChange):
    return workflow.manual_stage(request.auth, application_id, payload)


@router.get('/applications/{application_id}/history/', response=HistoryOut)
def application_history(request, application_id: UUID):
    return workflow.get_history(request.auth, application_id)

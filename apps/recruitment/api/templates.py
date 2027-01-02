from uuid import UUID
from ninja import Query, Router, Status
from apps.common import permissions as P
from apps.common.authorization import require_permission
from apps.people.api.schemas import Page
from apps.people.services.common import found
from apps.recruitment.api.workflow_schemas import (
    AutomaticEmailIn, AutomaticEmailOut, EmailDraft, EmailOut, PreviewOut, RejectionRequest, TemplateCreate, TemplateOut, TemplatePatch, TestSentOut,
)
from apps.recruitment.queries import applications, templates as queries
from apps.recruitment.services import automatic_emails, templates

router = Router(tags=['candidate email templates and messages'])


@router.get('/email-templates/', response=list[TemplateOut])
def template_catalog(request):
    return templates.catalog(request.auth)


@router.post('/email-templates/', response={201: TemplateOut})
def create_template(request, payload: TemplateCreate):
    return Status(201, templates.create(request.auth, payload.model_dump()))


@router.patch('/email-templates/{template_id}/', response=TemplateOut)
def update_template(request, template_id: UUID, payload: TemplatePatch):
    return templates.patch(request.auth, template_id, payload.model_dump(exclude_unset=True))


@router.get('/automatic-emails/', response=list[AutomaticEmailOut])
def automatic_catalog(request):
    return automatic_emails.catalog(request.auth)


@router.put('/automatic-emails/{key}/', response=AutomaticEmailOut)
def save_automatic(request, key: str, payload: AutomaticEmailIn):
    return automatic_emails.save(request.auth, key, payload)


@router.post('/automatic-emails/{key}/preview/', response=PreviewOut)
def preview_automatic(request, key: str, payload: EmailDraft):
    return automatic_emails.preview(request.auth, key, payload)


@router.post('/automatic-emails/{key}/test/', response={202: TestSentOut})
def test_automatic(request, key: str, payload: EmailDraft):
    return Status(202, automatic_emails.send_test(request.auth, key, payload))


@router.post('/applications/{application_id}/rejection-email/', response={202: EmailOut})
def request_rejection_email(request, application_id: UUID, payload: RejectionRequest):
    return Status(202, templates.queue_rejection(request.auth, application_id, payload))


@router.post('/applications/{application_id}/on-hold-email/', response={202: EmailOut})
def request_on_hold_email(request, application_id: UUID, payload: RejectionRequest):
    return Status(202, templates.queue_on_hold(request.auth, application_id, payload))


@router.get('/applications/{application_id}/emails/', response=Page[EmailOut])
def email_history(request, application_id: UUID, limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
    require_permission(request.auth, P.CANDIDATES_READ)
    found(applications.get(request.auth, application_id), 'Application')
    return queries.messages(application_id, limit, offset)

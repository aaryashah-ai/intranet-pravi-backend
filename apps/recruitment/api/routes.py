from uuid import UUID

from django.conf import settings
from django.views.decorators.clickjacking import xframe_options_sameorigin
from ninja import File, Form, Query, Router, Status
from ninja.errors import HttpError
from ninja.files import UploadedFile

from apps.common import permissions as P
from apps.common.authorization import has_permission, require_permission
from apps.common.db.rls import with_rls
from apps.common.services.files import check_unchanged, file_response
from apps.common.services.formatting import to_html, to_text
from apps.people.services.common import found
from apps.recruitment.queries import applications, jobs, retention
from apps.recruitment.services import intake, protection, todo
from apps.recruitment.services import jobs as job_services
from apps.recruitment.services.access_log import record_open
from apps.recruitment.steps import Step
from .schemas import (
    ApplicationDetail, ApplicationInput, ApplicationOut, ChannelOut, ChannelPatch,
    ConsentNotice, IntakeAccepted, JobChannelOut, JobCreate, JobOut, JobPatch, JobStatus, Page, PendingChannel,
    Platform, PublicJob, RetentionCandidate, Source, TodoOut, VersionCreate,
)
from .reviews import router as reviews_router
from .screening import router as screening_router
from .templates import router as templates_router
from .imports import router as imports_router
from .resume_zips import router as resume_zips_router
from .interviews import router as interviews_router
from .offers import router as offers_router

router = Router(tags=['recruitment'])
public_router = Router(tags=['public careers'], auth=None)


def require_candidate_reader(actor):
    if not any(has_permission(actor, key) for key in (P.CANDIDATES_READ, P.REVIEW, P.INTERVIEW, P.INTERVIEWS_READ)):
        raise HttpError(403, 'Permission denied')


@router.get('/jobs/', response=Page[JobOut])
def list_jobs(request, status: JobStatus | None = None, department_id: UUID | None = None,
              search: str = Query('', max_length=200),
              limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
    require_permission(request.auth, P.JOBS_READ)
    return jobs.page(status=status, department_id=department_id, search=search, limit=limit, offset=offset)


@router.post('/jobs/', response={201: JobOut})
def create_job(request, payload: JobCreate):
    return Status(201, job_services.create(request.auth, payload.model_dump()))


@router.get('/jobs/{job_id}/', response=JobOut)
def job_detail(request, job_id: UUID):
    require_permission(request.auth, P.JOBS_READ)
    return found(jobs.get(job_id), 'Job')


@router.patch('/jobs/{job_id}/', response=JobOut)
def update_job(request, job_id: UUID, payload: JobPatch):
    return job_services.patch(request.auth, job_id, payload.model_dump(exclude_unset=True))


@router.post('/jobs/{job_id}/versions/', response={201: JobOut})
def open_version(request, job_id: UUID, payload: VersionCreate):
    return Status(201, job_services.create_version(request.auth, job_id, payload.model_dump()))


@router.get('/todo/', response=list[TodoOut])
@with_rls
def my_todo(request):
    return todo.lines(request.auth)


@router.get('/jobs/{job_id}/channels/', response=list[ChannelOut])
def list_channels(request, job_id: UUID):
    require_permission(request.auth, P.JOBS_READ)
    found(jobs.get(job_id), 'Job')
    return jobs.channels(job_id)


@router.patch('/jobs/{job_id}/channels/{platform}/', response=ChannelOut)
def update_channel(request, job_id: UUID, platform: Platform, payload: ChannelPatch):
    return job_services.patch_channel(request.auth, job_id, platform, payload.model_dump(exclude_unset=True))


@router.get('/channels/', response=list[JobChannelOut])
def all_channels(request):
    """The platforms of every job at once, for the list of jobs."""
    require_permission(request.auth, P.JOBS_READ)
    return jobs.all_channels()


@router.get('/channels/to-post/', response=Page[PendingChannel])
def channels_to_post(request, limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
    require_permission(request.auth, P.JOBS_READ)
    return jobs.channels_to_post(limit, offset)


@router.get('/applications/', response=Page[ApplicationOut])
@with_rls
def list_applications(request, search: str = Query('', max_length=200), job_id: UUID | None = None,
                      department_id: UUID | None = None, step: Step | None = None, channel: Source | None = None,
                      limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0)):
    require_candidate_reader(request.auth)
    return applications.page(request.auth, search=search, job_id=job_id, department_id=department_id,
                             step=step, channel=channel, limit=limit, offset=offset)


@router.get('/applications/{application_id}/', response=ApplicationDetail)
@with_rls
def application_detail(request, application_id: UUID):
    require_candidate_reader(request.auth)
    row = found(applications.get(request.auth, application_id), 'Application')
    row['resumes'] = applications.resumes(application_id)
    record_open(request.auth, application_id, 'profile')
    return row


@router.get('/resumes/{resume_id}/content/')
@xframe_options_sameorigin
def resume_content(request, resume_id: UUID, download: bool = False):
    require_candidate_reader(request.auth)
    row = found(applications.resume(request.auth, resume_id), 'Resume')
    content = bytes(row['content'])
    check_unchanged(content, row['content_sha256'], f'Resume {resume_id}')
    record_open(request.auth, row['application_id'], 'resume')
    return file_response(content, name=row['file_name'], mime_type=row['mime_type'],
                         download=download or row['mime_type'] != 'application/pdf')


@router.get('/retention/', response=Page[RetentionCandidate])
def candidates_past_review_date(request, limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0, le=100_000)):
    # Read only: the anonymize_candidates command removes details, and only once that is approved.
    require_permission(request.auth, P.CANDIDATES_READ)
    return retention.review_page(limit, offset)


@public_router.get('/consent/', response=ConsentNotice)
def consent_notice(request):
    protection.configuration()
    return {'version': settings.RECRUITMENT_CONSENT_VERSION, 'text': settings.RECRUITMENT_CONSENT_TEXT}


def for_visitors(job):
    return {**job, 'description': to_text(job['description']), 'description_html': to_html(job['description'])}


@public_router.get('/jobs/', response=Page[PublicJob])
def public_jobs(request, limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
    page = jobs.public_page(limit, offset)
    return {**page, 'items': [for_visitors(job) for job in page['items']]}


@public_router.get('/jobs/{slug}/', response=PublicJob)
def public_job(request, slug: str, tracking_code: str | None = Query(None, max_length=128)):
    return for_visitors(found(jobs.public_get(slug, tracking_code), 'Job'))


@public_router.post('/jobs/{slug}/apply/', response={202: IntakeAccepted})
def public_apply(request, slug: str, payload: Form[ApplicationInput], resume: File[UploadedFile]):
    # Ninja extracts declared form fields before Pydantic, so explicitly reject extras/duplicates.
    if (set(request.POST) - set(ApplicationInput.model_fields)
            or any(len(request.POST.getlist(key)) != 1 for key in request.POST)
            or set(request.FILES) != {'resume'}):
        raise HttpError(422, 'Unexpected or repeated application fields')
    return Status(202, intake.apply(slug, payload, resume))


router.add_router('', reviews_router)
router.add_router('', screening_router)
router.add_router('', templates_router)
router.add_router('', imports_router)
router.add_router('', resume_zips_router)
router.add_router('', interviews_router)
router.add_router('', offers_router)

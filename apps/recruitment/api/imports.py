from uuid import UUID
from ninja import File, Form, Router
from ninja.errors import HttpError
from ninja.files import UploadedFile
from apps.recruitment.api.workflow_schemas import ImportResult
from apps.recruitment.services.imports import import_file

router = Router(tags=['candidate spreadsheet imports'])


@router.post('/imports/', response=ImportResult)
def import_candidates(request, job_id: Form[UUID], request_id: Form[UUID],
                      file: File[UploadedFile], dry_run: Form[bool] = True):
    if (set(request.POST) - {'job_id', 'request_id', 'dry_run'}
            or any(len(request.POST.getlist(key)) != 1 for key in request.POST)
            or set(request.FILES) != {'file'}):
        raise HttpError(422, 'Unexpected or repeated import fields')
    return import_file(request.auth, job_id, request_id, dry_run, file)

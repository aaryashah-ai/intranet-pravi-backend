from typing import Literal
from uuid import UUID

from ninja import File, Form, Router
from ninja.errors import HttpError
from ninja.files import UploadedFile
from pydantic import TypeAdapter, ValidationError

from apps.recruitment.api.workflow_schemas import ZipPeople, ZipResult, ZipResumes
from apps.recruitment.services import resume_zips

router = Router(tags=['candidates from a ZIP'])
PEOPLE = TypeAdapter(ZipPeople)


def only(request, *fields):
    if (set(request.POST) != set(fields) or any(len(request.POST.getlist(key)) != 1 for key in request.POST)
            or set(request.FILES) != {'file'}):
        raise HttpError(422, 'Unexpected or repeated fields')


@router.post('/resume-zips/read/', response=ZipResumes)
def read_resume_zip(request, job_id: Form[UUID], file: File[UploadedFile]):
    """The name, email and phone number each resume seems to have. HR checks them, and nothing is saved."""
    only(request, 'job_id')
    return resume_zips.read_zip(request.auth, job_id, file)


@router.post('/resume-zips/', response=ZipResult)
def add_from_resume_zip(request, job_id: Form[UUID], request_id: Form[UUID], channel: Form[Literal['referral', 'import']],
                        people: Form[str], file: File[UploadedFile]):
    """The same ZIP again, with the list HR has checked as JSON in people."""
    only(request, 'job_id', 'request_id', 'channel', 'people')
    try:
        checked = PEOPLE.validate_json(people)
    except ValidationError as exc:
        where = exc.errors()[0]['loc']
        raise HttpError(422, f"Check the {str(where[-1]).replace('_', ' ')} of person {int(where[0]) + 1}" if len(where) > 1
                        else 'Send between 1 and 50 people') from exc
    return resume_zips.add_people(request.auth, job_id, request_id, channel, checked, file)

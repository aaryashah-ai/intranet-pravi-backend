from uuid import UUID

from django.views.decorators.clickjacking import xframe_options_sameorigin
from ninja import File, Query, Router, Status
from ninja.errors import HttpError
from ninja.files import UploadedFile

from apps.common.authentication import JoinerAuth
from apps.common.db.rls import with_rls
from apps.common.services.files import file_response
from apps.onboarding.api.schemas import (
    AddressOut, AnswerIn, Check, DocumentOut, EmployeeDocuments, FormIn, FormOut, Joiner, OpenLink, Overview, OwnAnswer, OwnForms, PasswordOut, Patch, PathOut,
    Result, Setup, Start, StatusOut, Submit, TryAgain, Verify, Welcome,
)
from apps.onboarding.services import documents, forms, joiners, own, welcome

router = Router(tags=['onboarding'])
# For a new joiner who signed in: their forms, until HR has verified them.
own_router = Router(tags=['my onboarding'], auth=JoinerAuth())
# For everybody who works here: their own documents.
documents_router = Router(tags=['my documents'])
# For people who cannot sign in yet. Every request checks the private link itself.
public_router = Router(tags=['welcome'], auth=None)


@router.get('/', response=Overview)
@with_rls
def overview(request):
    return joiners.overview(request.auth)


@router.post('/', response=Result)
@with_rls
def start(request, payload: Start):
    return joiners.start(request.auth, payload.model_dump())


@router.get('/setup/', response=Setup)
@with_rls
def setup(request, application_id: UUID | None = None):
    return joiners.setup(request.auth, application_id)


@router.get('/address/', response=AddressOut)
@with_rls
def address(request, name: str = Query('', max_length=64), full_name: str = Query('', max_length=200), application_id: UUID | None = None):
    if not (name or full_name.strip()):
        raise HttpError(400, 'Give an address or a name')
    return joiners.address(request.auth, name=name, full_name=full_name, application_id=application_id)


@router.get('/forms/', response=list[FormOut])
@with_rls
def form_templates(request):
    return forms.templates(request.auth)


@router.post('/forms/', response=FormOut)
@with_rls
def add_form(request, payload: FormIn):
    return forms.save(request.auth, None, **payload.model_dump())


@router.put('/forms/{form_id}/', response=FormOut)
@with_rls
def save_form(request, form_id: UUID, payload: FormIn):
    return forms.save(request.auth, form_id, **payload.model_dump())


@router.delete('/forms/{form_id}/', response={204: None})
@with_rls
def remove_form(request, form_id: UUID):
    forms.remove(request.auth, form_id)
    return Status(204, None)


@router.get('/files/{file_id}/')
@xframe_options_sameorigin
@with_rls
def open_file(request, file_id: UUID, download: bool = False):
    file = joiners.open_file(request.auth, file_id)
    return file_response(file['content'], name=file['file_name'], mime_type=file['mime_type'], download=download)


@router.get('/employees/{employee_id}/', response=EmployeeDocuments)
@with_rls
def employee_documents(request, employee_id: UUID):
    return documents.of_employee(request.auth, employee_id)


@router.get('/{onboarding_id}/', response=Joiner)
@with_rls
def detail(request, onboarding_id: UUID):
    return joiners.detail(request.auth, onboarding_id)


@router.patch('/{onboarding_id}/', response=Result)
@with_rls
def patch(request, onboarding_id: UUID, payload: Patch):
    return joiners.patch(request.auth, onboarding_id, payload.model_dump(exclude_unset=True))


@router.post('/{onboarding_id}/send/', response=Result)
@with_rls
def send_again(request, onboarding_id: UUID):
    return joiners.send_again(request.auth, onboarding_id)


@router.post('/{onboarding_id}/practice-link/', response=PathOut)
@with_rls
def practice_link(request, onboarding_id: UUID):
    return joiners.practice_link(request.auth, onboarding_id)


@router.post('/{onboarding_id}/check/', response=Result)
@with_rls
def check(request, onboarding_id: UUID, payload: Check):
    return joiners.check(request.auth, onboarding_id, **payload.model_dump())


@router.post('/{onboarding_id}/send-back/', response=Result)
@with_rls
def send_back(request, onboarding_id: UUID):
    return joiners.send_back(request.auth, onboarding_id)


@router.post('/{onboarding_id}/verify/', response=Result)
@with_rls
def verify(request, onboarding_id: UUID, payload: Verify):
    return joiners.verify(request.auth, onboarding_id, joining_on=payload.joining_on)


@router.post('/{onboarding_id}/try-again/', response=Result)
@with_rls
def try_again(request, onboarding_id: UUID, payload: TryAgain):
    return joiners.try_again(request.auth, onboarding_id, **payload.model_dump())


@router.post('/{onboarding_id}/stop/', response=Result)
@with_rls
def stop(request, onboarding_id: UUID):
    return joiners.stop(request.auth, onboarding_id)


# ---------- the new joiner, signed in ----------
@own_router.get('/', response=OwnForms)
def own_forms(request):
    return own.forms(request.auth)


@own_router.patch('/answers/{answer_id}/', response=OwnAnswer)
def save_answer(request, answer_id: UUID, payload: AnswerIn):
    return own.save(request.auth, answer_id, value=payload.value, later_on=payload.later_on)


@own_router.post('/answers/{answer_id}/files/', response=OwnAnswer)
def upload(request, answer_id: UUID, file: UploadedFile = File(...)):
    return own.upload(request.auth, answer_id, file)


@own_router.delete('/answers/{answer_id}/files/{file_id}/', response=OwnAnswer)
def remove_file(request, answer_id: UUID, file_id: UUID):
    return own.remove_file(request.auth, answer_id, file_id)


@own_router.get('/files/{file_id}/')
@xframe_options_sameorigin
def open_uploaded_file(request, file_id: UUID, download: bool = False):
    file = own.open_file(request.auth, file_id)
    return file_response(file['content'], name=file['file_name'], mime_type=file['mime_type'], download=download)


@own_router.post('/submit/', response=StatusOut)
def submit(request, payload: Submit):
    return own.submit(request.auth, notice_version=payload.notice_version)


# ---------- somebody who works here ----------
@documents_router.get('/', response=list[DocumentOut])
def own_documents(request):
    return documents.own(request.auth)


@documents_router.post('/{answer_id}/files/', response=DocumentOut)
def upload_document(request, answer_id: UUID, file: UploadedFile = File(...)):
    return documents.upload(request.auth, answer_id, file)


@documents_router.delete('/{answer_id}/files/{file_id}/', response=list[DocumentOut])
def remove_document(request, answer_id: UUID, file_id: UUID):
    return documents.remove_file(request.auth, answer_id, file_id)


@documents_router.get('/files/{file_id}/')
@xframe_options_sameorigin
def open_own_document(request, file_id: UUID, download: bool = False):
    file = documents.open_own(request.auth, file_id)
    return file_response(file['content'], name=file['file_name'], mime_type=file['mime_type'], download=download)


# ---------- the page behind the first email ----------
@public_router.post('/', response=Welcome)
def welcome_details(request, payload: OpenLink):
    return welcome.details(request, payload.key)


@public_router.post('/password/', response=PasswordOut)
def password(request, payload: OpenLink):
    return welcome.show_password(request, payload.key)

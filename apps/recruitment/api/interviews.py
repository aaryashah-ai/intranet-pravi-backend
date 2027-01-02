from uuid import UUID
from ninja import Query, Router, Status
from apps.recruitment.api.interview_schemas import (
    Configuration, QuestionSet, Schedule, Reschedule, Cancel, Submission, Confidential,
    Reason, SkipDecision, AccessDecision, ExtraQuestion, ExtraAnswer, Confirmation,
    ConfigurationOut, InterviewOut, FeedbackOut, SkipOut, AccessOut, AccessRecord, Identifier, ConfidentialOut,
    InterviewEmailOut, JobRound, ListedRound,
)
from apps.people.api.schemas import Page
from apps.recruitment.queries import interviews as queries
from apps.recruitment.services import interview_emails, interview_sync, interviews as service
from apps.recruitment.services.access_log import record_open

router = Router(tags=['interviews and feedback'])


@router.get('/feedback-skips/pending/', response=list[SkipOut])
def pending_skips(request, limit: int = Query(100, ge=1, le=100), offset: int = Query(0, ge=0)):
    return service.pending_skips(request.auth,limit,offset)


@router.get('/settings/interviews/', response=ConfigurationOut)
def configuration(request):
    return service.configuration(request.auth)


@router.put('/settings/interviews/', response=ConfigurationOut)
def configure(request, payload: Configuration):
    return service.configure(request.auth,payload)


@router.put('/interview-rounds/{position}/questions/', response=ConfigurationOut)
def questions(request, position: int, payload: QuestionSet):
    return service.edit_questions(request.auth,position,payload)


@router.get('/jobs/{job_id}/feedback-forms/', response=list[JobRound])
def job_forms(request, job_id: UUID):
    return service.job_forms(request.auth,job_id)


@router.put('/jobs/{job_id}/feedback-forms/{position}/', response=list[JobRound])
def job_form(request, job_id: UUID, position: int, payload: QuestionSet):
    return service.edit_job_form(request.auth,job_id,position,payload)


@router.delete('/jobs/{job_id}/feedback-forms/{position}/', response=list[JobRound])
def standard_form(request, job_id: UUID, position: int):
    return service.edit_job_form(request.auth,job_id,position)


@router.get('/applications/{application_id}/interviews/', response=list[InterviewOut])
def application_interviews(request, application_id: UUID):
    return service.list_interviews(request.auth,application_id)


@router.post('/applications/{application_id}/interviews/', response={201:InterviewOut})
def schedule(request, application_id: UUID, payload: Schedule):
    return Status(201,service.schedule(request.auth,application_id,payload))


@router.get('/interviews/', response=Page[ListedRound])
def listed_rounds(request, limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0)):
    return service.list_rounds(request.auth,limit,offset)


@router.get('/interviews/{interview_id}/', response=InterviewOut)
def interview(request, interview_id: UUID):
    return service.detail(request.auth,interview_id)


@router.post('/interviews/{interview_id}/reschedule/', response=InterviewOut)
def reschedule(request, interview_id: UUID, payload: Reschedule):
    return service.update_time(request.auth,interview_id,payload)


@router.post('/interviews/{interview_id}/cancel/', response=InterviewOut)
def cancel(request, interview_id: UUID, payload: Cancel):
    return service.update_time(request.auth,interview_id,payload,cancel=True)


@router.post('/interviews/{interview_id}/confirm/', response=InterviewOut)
def confirm(request, interview_id: UUID, payload: Confirmation):
    return service.confirm(request.auth,interview_id,payload)


@router.post('/interviews/{interview_id}/retry-sync/', response=InterviewOut)
def retry_sync(request, interview_id: UUID):
    return interview_sync.retry(request.auth,interview_id)


@router.post('/interviews/{interview_id}/emails/{message_id}/send-again/', response=list[InterviewEmailOut])
def send_email_again(request, interview_id: UUID, message_id: UUID):
    return interview_emails.send_again(request.auth,interview_id,message_id)


@router.get('/interviews/{interview_id}/feedback/', response=FeedbackOut)
def feedback(request, interview_id: UUID):
    result = service.read_feedback(request.auth,interview_id)
    record_open(request.auth,queries.get(interview_id)['application_id'],'feedback')
    return result


@router.post('/interviews/{interview_id}/feedback/', response={201:FeedbackOut})
def submit(request, interview_id: UUID, payload: Submission):
    return Status(201,service.submit(request.auth,interview_id,payload))


@router.patch('/interviews/{interview_id}/feedback/confidential/', response=ConfidentialOut)
def confidential(request, interview_id: UUID, payload: Confidential):
    return service.confidential(request.auth,interview_id,payload)


@router.get('/interviews/{interview_id}/skips/', response=list[SkipOut])
def skips(request, interview_id: UUID):
    return service.skip_history(request.auth,interview_id)


@router.post('/interviews/{interview_id}/skips/', response={201:Identifier})
def request_skip(request, interview_id: UUID, payload: Reason):
    return Status(201,service.request_skip(request.auth,interview_id,payload))


@router.post('/feedback-skips/{skip_id}/decision/', response=SkipOut)
def decide_skip(request, skip_id: UUID, payload: SkipDecision):
    return service.decide_skip(request.auth,skip_id,payload)


@router.post('/interviews/{interview_id}/excuse/', response=Identifier)
def excuse(request, interview_id: UUID, payload: Reason):
    return service.excuse(request.auth,interview_id,payload)


@router.post('/interviews/{interview_id}/feedback/access-request/', response=AccessOut)
def request_access(request, interview_id: UUID):
    return service.access(request.auth,interview_id)


@router.put('/interviews/{interview_id}/feedback/access/', response=AccessOut)
def decide_access(request, interview_id: UUID, payload: AccessDecision):
    return service.access(request.auth,interview_id,payload)


@router.get('/interviews/{interview_id}/feedback/access/', response=list[AccessRecord])
def access_list(request, interview_id: UUID):
    return service.access_list(request.auth,interview_id)


@router.post('/interviews/{interview_id}/feedback/questions/', response={201:Identifier})
def extra_question(request, interview_id: UUID, payload: ExtraQuestion):
    return Status(201,service.request_extra(request.auth,interview_id,payload))


@router.post('/feedback-questions/{extra_id}/answer/', response=Identifier)
def extra_answer(request, extra_id: UUID, payload: ExtraAnswer):
    return service.answer_extra(request.auth,extra_id,payload)

"""Endpoints of Ask Sarthi, under /api/v1/ai/. Everything needs ai.use, and gives only what the person has access to."""
from functools import wraps
from uuid import UUID

from django.conf import settings
from django.http import StreamingHttpResponse
from ninja import Query, Router, Status
from ninja.errors import HttpError

from apps.common import permissions as P
from apps.assistant.api.schemas import (
    AnswerIn, ChatIn, ConfirmIn, ConversationOut, OptionOut, RatingIn, StartedOut, StatusOut, TaskCardOut,
    TaskIn, UsageOut,
)
from apps.assistant.queries import conversations, usage
from apps.assistant.services import chat, limits, overview
from apps.assistant.tasks import engine
from apps.assistant.tools.registry import USE
from apps.common.authorization import require_permission
from apps.common.db.rls import with_rls

router = Router(tags=['assistant'])


def for_users(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        require_permission(request.auth, USE)
        return view(request, *args, **kwargs)
    return with_rls(wrapped)


def must_be_on():
    if not limits.enabled():
        raise HttpError(503, 'The assistant is switched off')


@router.get('/status/', response=StatusOut)
@for_users
def status(request):
    conversations.forget_outdated(request.auth.id, request.auth.permissions)
    return {'enabled': limits.enabled(), 'left': limits.left(request.auth.id), 'free_tier': settings.AI_FREE_TIER,
            'suggestions': overview.suggestions(request.auth)}


@router.post('/chat/')
@for_users
def ask(request, payload: ChatIn):
    must_be_on()
    response = StreamingHttpResponse(chat.Conversation(request.auth, payload).events(), content_type='text/event-stream')
    response['X-Accel-Buffering'] = 'no'  # A proxy must pass every piece on at once.
    return response


@router.post('/tasks/', response={201: StartedOut})
@for_users
def start_task(request, payload: TaskIn):
    """From a button. No AI is used, and it does not count as a question."""
    must_be_on()
    actor, conversation_id = request.auth, payload.conversation_id
    task = engine.task_for(actor, payload.task)
    if conversation_id is None:
        conversation_id = conversations.create(actor.id, task.title, actor.permissions)
    elif not conversations.owned(actor.id, conversation_id, actor.permissions):
        raise HttpError(404, 'This conversation no longer exists. Start a new one.')
    card = engine.start(actor, conversation_id, payload.task, payload.details)
    conversations.add_message(actor.id, conversation_id, 'assistant', {'text': '', 'cards': [{'type': 'task', 'id': card['id']}]})
    conversations.touch(actor.id, conversation_id, actor.permissions)
    return Status(201, {'conversation_id': conversation_id, 'card': card})


@router.patch('/drafts/{draft_id}/', response=TaskCardOut)
@for_users
def answer(request, draft_id: UUID, payload: AnswerIn):
    return engine.answer(request.auth, draft_id, payload.key, payload.value)


@router.get('/drafts/{draft_id}/options/', response=list[OptionOut])
@for_users
def options(request, draft_id: UUID, key: str = Query(max_length=40), search: str = Query('', max_length=100)):
    return engine.find_options(request.auth, draft_id, key, search)


@router.post('/drafts/{draft_id}/confirm/', response=TaskCardOut)
@for_users
def confirm(request, draft_id: UUID, payload: ConfirmIn):
    return engine.confirm(request.auth, draft_id, payload.version, payload.check)


@router.delete('/drafts/{draft_id}/', response=TaskCardOut)
@for_users
def cancel(request, draft_id: UUID):
    return engine.cancel(request.auth, draft_id)


@router.get('/conversation/', response=ConversationOut)
@for_users
def open_conversation(request):
    """The one conversation of this person, or an empty one."""
    conversations.forget_outdated(request.auth.id, request.auth.permissions)
    conversation_id = conversations.current(request.auth.id)
    return {'id': conversation_id, 'messages': chat.history(request.auth, conversation_id) if conversation_id else []}


@router.delete('/conversation/', response={204: None})
@for_users
def delete_conversation(request):
    conversations.delete(request.auth.id)
    return Status(204, None)


@router.post('/messages/{message_id}/rating/', response={204: None})
@for_users
def rate(request, message_id: UUID, payload: RatingIn):
    if not conversations.rate(request.auth.id, message_id, payload.helpful):
        raise HttpError(404, 'Message not found')
    return Status(204, None)


@router.get('/usage/', response=UsageOut)
@with_rls
def read_usage(request):
    """How often it is used. Never who asked what."""
    require_permission(request.auth, P.ASSISTANT_USAGE_READ)
    return {'days': usage.by_day(), 'tools': usage.by_tool()}

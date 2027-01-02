"""One question from start to end, as a stream of events.

This runs after the view has returned, so outside its transaction. Everything that touches the database opens its own short
one for the person, and nothing is open while we wait for the AI.
"""
import json
import logging
import re
import time

from django.core.serializers.json import DjangoJSONEncoder
from ninja.errors import HttpError

from apps.assistant.providers import provider
from apps.assistant.providers.base import ProviderError
from apps.assistant.queries import conversations, usage
from apps.assistant.services import limits, summaries
from apps.assistant.services.prompt import system
from apps.assistant.tasks import engine
from apps.assistant.tools import every, registry  # noqa: F401
from apps.assistant.tools.tasks import on_card
from apps.common.db.rls import rls_context
from apps.people.services.common import today
from apps.recruitment.queries import applications

logger = logging.getLogger(__name__)
REMEMBER = 12
TROUBLE = 'Something went wrong. Try again.'
NO_ANSWER = 'I have no answer to this. Try saying it differently.'
NOT_ALL = 'I could not finish the rest just now. Ask me again for what is missing.'
# Asks for something else beside the task, as in "apply for leave on Monday and tell me who is away".
MORE = re.compile(r'\balso\b|\band (then )?(tell|show|what|how|who|when|which|is|are|do|does)\b|\?.*\w.*\?', re.IGNORECASE | re.DOTALL)
NUDGE = 'You have not answered yet. Answer now, or call the tool that is needed.'
SUMMARY_TITLES = {'candidate': 'Summarise this candidate', 'round': 'Summarise the feedback of this round',
                  'rounds': 'Summarise the feedback of all rounds', 'prepare': 'Prepare me for this interview'}


def event(kind, data):
    return f'event: {kind}\ndata: {json.dumps(data, cls=DjangoJSONEncoder)}\n\n'


def stored(card):
    """How a card is kept. A task is looked up again when it is shown, and private details are not kept."""
    if card['type'] == 'task':
        return {'type': 'task', 'id': card['id']}
    if card.get('private'):
        return {'type': 'facts', 'title': card['title'], 'href': card.get('href'), 'rows': [
            {'label': 'Private', 'value': 'Not kept in the history. Ask again to see it.'}]}
    return card


def shown(card):
    return card['view'] if card['type'] == 'task' else {key: value for key, value in card.items() if key != 'private'}


def remembered(message, actor):
    """An earlier message for the AI: the text and what kind of cards there were, never what was on them."""
    body = message['body']
    notes = []
    for card in body.get('cards', []):
        if card['type'] != 'task':
            notes.append(f"[Card shown: {card['type']}]")
        elif row := conversations.draft(actor.id, card['id']):
            notes.append(f"[Task card {row['task']}: {row['status']}]")
    return {'role': message['role'], 'content': '\n'.join([body.get('text', ''), *notes]).strip() or '[No text]'}


def open_card(actor, conversation_id):
    """The card that waits for the person, so "make it the second half" is understood. Never what they wrote on it."""
    row = conversations.open_draft(actor.id, conversation_id)
    if row is None:
        return ''
    try:
        known = on_card(engine.card(actor, row)).data
    except HttpError:  # Not theirs to do any more.
        return ''
    return (f"\n\nOpen on their screen now: the card {row['task']}, with {registry.as_text(known['filled_in'])}. It still asks for: "
            f"{known['still_needed'] or 'nothing, they only have to confirm it'}. If their message answers that or changes this task, call change_task "
            'with only what is new. If they say it again or want something else, call start_task.')


def begin(user, payload):
    """Check, count and save the question. Gives what the AI starts with."""
    with rls_context(user.id):
        actor = registry.allowed_actor(user)
        limits.take(actor.id)
        conversations.forget_outdated(actor.id, actor.permissions)
        question = payload.message or SUMMARY_TITLES[payload.summary.kind]
        if payload.conversation_id is None:
            conversation_id = conversations.create(actor.id, question[:80], actor.permissions)
        elif conversations.owned(actor.id, payload.conversation_id, actor.permissions):
            conversation_id = payload.conversation_id
        else:
            raise HttpError(404, 'This conversation no longer exists. Start a new one.')
        earlier = [remembered(message, actor) for message in conversations.messages(actor.id, conversation_id, REMEMBER)]
        if earlier and earlier[-1] == {'role': 'user', 'content': question.strip()}:
            earlier.pop()  # It got no answer and they try again, so it is not kept twice.
        else:
            conversations.add_message(actor.id, conversation_id, 'user', {'text': question})
        conversations.touch(actor.id, conversation_id, actor.permissions)
        context = open_card(actor, conversation_id)
        if payload.application_id and any(item.name == 'find_candidates' for item in registry.available(actor)):
            row = applications.get(actor, payload.application_id)
            if row:
                context += f"\n\nOn their screen: the candidate {json.dumps(row['full_name'])}, application_id {row['id']}. \"This candidate\" means them."
        tools = [registry.specification(item, actor) for item in registry.available(actor)]
        return actor, conversation_id, [{'role': 'system', 'content': system(actor, context)}, *earlier, {'role': 'user', 'content': question}], tools


class Conversation:
    def __init__(self, user, payload):
        self.user, self.payload = user, payload
        self.text, self.cards, self.sources, self.sent, self.received = '', [], [], 0, 0

    def count(self, answer):
        if answer:
            self.sent, self.received = self.sent + answer.sent, self.received + answer.received

    def use(self, name, arguments, conversation_id, deadline):
        """Run a tool: yields events, and returns what the AI is told."""
        item = registry.TOOLS.get(name)
        yield event('step', {'text': item.step if item else 'Looking'})
        outcome, result = registry.call(self.user, name, arguments, conversation_id)
        cards = list(result.cards)
        if result.material:
            yield event('step', {'text': 'Writing the summary'})
            card, answer = summaries.write(result.material, provider().stream, deadline)
            self.count(answer)
            cards.append(card)
        for card in cards:
            # A changed task takes the place of its earlier card.
            self.cards = [known for known in self.cards if not (card['type'] == 'task' and known.get('id') == card['id'])] + [stored(card)]
            yield event('card', shown(card))
        self.sources += [source for source in result.sources if source not in self.sources]
        data = result.data
        if cards and outcome == 'ok' and isinstance(data, dict):
            # Said beside the data, because an AI otherwise likes to write the same list once more.
            data = {**data, 'on_screen': 'The person already sees this on a card. Reply in one short sentence, without a list and without mentioning a card.'}
        return outcome, data

    def answer(self, messages, tools, conversation_id, deadline):
        nudged = False
        for number in range(limits.ROUNDS):
            answer = None
            try:
                # In the last round it has to answer with what it has.
                for part in provider().stream(messages, tools if number < limits.ROUNDS - 1 else (), deadline=deadline):
                    if isinstance(part, str):
                        self.text += part
                        yield event('text', {'text': part})
                    else:
                        answer = part
            except ProviderError as error:
                if not self.cards:
                    raise
                # What was found is on the screen and right. Only the words after it are missing.
                logger.warning('Assistant answer stopped after its cards: %s', error)
                if not self.text.strip():
                    self.text = NOT_ALL
                    yield event('text', {'text': NOT_ALL})
                return
            self.count(answer)
            if not answer.calls:
                if self.text.strip() or self.cards:
                    return
                if nudged:
                    raise ProviderError(NO_ANSWER)
                nudged = True
                messages.append({'role': 'system', 'content': NUDGE})
                continue
            messages.append({'role': 'assistant', 'content': answer.text or None, 'tool_calls': [call.raw for call in answer.calls]})
            on_cards = len(answer.calls) <= 6
            for call in answer.calls[:6]:
                try:
                    arguments = json.loads(call.arguments or '{}')
                except ValueError:
                    arguments = None
                outcome, data = yield from self.use(call.name, arguments, conversation_id, deadline)
                on_cards = on_cards and outcome == 'ok' and call.name in ('start_task', 'change_task')
                messages.append({'role': 'tool', 'tool_call_id': call.id, 'content': registry.as_text(data)[:30_000]})
            for call in answer.calls[6:]:
                messages.append({'role': 'tool', 'tool_call_id': call.id, 'content': 'Too many at once. Ask again if needed.'})
            if on_cards and not (number == 0 and MORE.search(self.payload.message or '')):
                return  # The card says and asks everything, so another call to the AI would add nothing.
            if self.text:
                self.text += '\n\n'
                yield event('text', {'text': '\n\n'})

    def events(self):
        if not limits.AT_ONCE.acquire(blocking=False):
            yield event('error', {'message': 'The assistant is helping others right now. Try again in a few seconds.'})
            return
        conversation_id = None
        try:
            deadline = time.monotonic() + limits.SECONDS
            actor, conversation_id, messages, tools = begin(self.user, self.payload)
            yield event('start', {'conversation_id': conversation_id})
            if wanted := self.payload.summary:
                outcome, data = yield from self.use('summarize', wanted.model_dump(mode='json'), conversation_id, deadline)
                if outcome != 'ok':
                    raise HttpError(409, data['error'])
            else:
                yield from self.answer(messages, tools, conversation_id, deadline)
            yield self.finish(conversation_id)
        except (HttpError, ProviderError) as error:
            if conversation_id:
                self.save(conversation_id)
            yield event('error', {'message': error.message if isinstance(error, HttpError) else str(error)})
        except Exception:
            logger.exception('Assistant question failed')
            yield event('error', {'message': TROUBLE})
        finally:
            limits.AT_ONCE.release()

    def save(self, conversation_id):
        with rls_context(self.user.id):
            usage.add_tokens(self.user.id, today(), self.sent, self.received)
            if not (self.text.strip() or self.cards) or not conversations.owned(self.user.id, conversation_id, self.user.permissions):
                return None  # Nothing to keep, or deleted in the meantime.
            return conversations.add_message(self.user.id, conversation_id, 'assistant',
                                             {'text': self.text.strip(), 'cards': self.cards, 'sources': self.sources[:5]})

    def finish(self, conversation_id):
        message_id = self.save(conversation_id)
        with rls_context(self.user.id):
            return event('done', {'message_id': message_id, 'sources': self.sources[:5], 'left': limits.left(self.user.id)})


def history(actor, conversation_id):
    """A conversation as it can be shown again. Tasks are shown as they are now."""
    messages = []
    for message in conversations.messages(actor.id, conversation_id):
        body, cards = message['body'], []
        for card in body.get('cards', []):
            if card['type'] != 'task':
                cards.append(card)
            elif row := conversations.draft(actor.id, card['id']):
                try:
                    cards.append(engine.card(actor, row))
                except HttpError:
                    cards.append({**engine.closed_card(row), 'status': 'cancelled'})
        messages.append({'id': message['id'], 'role': message['role'], 'text': body.get('text', ''), 'cards': cards,
                         'sources': body.get('sources', []), 'helpful': message['helpful']})
    return messages

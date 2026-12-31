"""Start and change tasks. There is no tool to confirm one: only the person can, on the card."""
from typing import Annotated, Any, Literal

from ninja import Schema
from pydantic import BeforeValidator, Field

import apps.assistant.tasks.interviews
import apps.assistant.tasks.leave  # noqa: F401
from apps.assistant.tasks import engine
from apps.assistant.tools.registry import Result, tool


def as_said(details):
    """What the AI filled in, as texts. It writes several names as a list, and yes as true."""
    def text(value):
        if isinstance(value, bool):
            return 'yes' if value else 'no'
        return ', '.join(map(str, value)) if isinstance(value, list) else str(value)
    if not isinstance(details, dict):
        return details
    return {str(name)[:40]: text(value)[:2000] for name, value in list(details.items())[:12] if value is not None}


# Any value is accepted here, because some providers refuse the whole answer when a type is not exact. The task checks it.
Details = Annotated[dict[str, Any], BeforeValidator(as_said)]


class Start(Schema):
    task: Literal[tuple(engine.TASKS)]
    details: Details = Field({}, description='Everything the person said, by the names above, such as {"day": "2027-01-04"}. Never guess or invent a value')


class Change(Schema):
    details: Details = Field(min_length=1, description='By the names of the task, such as {"time": "15:00"}')


def on_card(card):
    """What the AI is told about a card. Not what is private: texts, and facts on the confirmation."""
    known = {row['label']: row['value'] for row in card['filled'] if row['kind'] != 'text'}
    question = card['question']
    return Result({'card': 'The card is on the screen and asks for the rest. Do not repeat its question or options.', 'filled_in': known,
                   'still_needed': question and question['label'], 'ready_to_confirm': card['confirm'] is not None, 'note': card['note']},
                  cards=[{'type': 'task', 'id': card['id'], 'view': card}])


def tasks_of(actor):
    return ' Tasks and their details: ' + ' '.join(
        f'{task.key} ({task.title}): {task.about}.' for task in engine.TASKS.values() if task.allowed(actor))


@tool('Starts something the person wants to do. A card asks them for what is missing, with buttons, and they confirm it there. '
      'Nothing is done before that. Call this at once, also when details are missing.', step='Preparing the task', params=Start,
      describe=tasks_of, in_conversation=True)
def start_task(actor, params, conversation_id):
    return on_card(engine.start(actor, conversation_id, params.task, params.details))


@tool('Changes details of the task that is open in this conversation, such as another day or time.', step='Changing the task',
      params=Change, in_conversation=True)
def change_task(actor, params, conversation_id):
    return on_card(engine.change(actor, conversation_id, params.details))

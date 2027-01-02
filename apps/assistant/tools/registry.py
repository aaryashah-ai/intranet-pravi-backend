"""The only door between the assistant and our data.

The AI can name a tool, never run one. Every call reads the person's access again, checks the tool, and then uses the same
service as the page, inside the person's row-level security context. A tool gives back two things: `data`, which goes to
the AI provider, and `cards`, which only the person sees. Private details belong in cards.
"""
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field

from ninja.errors import HttpError
from pydantic import ValidationError

from apps.common import permissions as P
from apps.assistant.queries import usage
from apps.common.authorization import has_permission, require_permission
from apps.common.db.rls import rls_context
from apps.common.services.actors import current_actor

logger = logging.getLogger(__name__)
USE = P.ASSISTANT_USE
# The same words for "not yours" and "does not exist", so the assistant cannot give away that something exists.
REFUSED = 'Not available. It does not exist, or you have no access to it.'
FAILED = 'This did not work.'


@dataclass
class Result:
    data: object = None  # For the AI. Never pay, contact details, call notes, leave reasons or documents.
    cards: list = field(default_factory=list)  # For the person only.
    sources: list = field(default_factory=list)  # Links to the pages the data comes from.
    material: object = None  # Text for a summary. Written by a separate AI call that has no tools.
    record_id: object = None


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    step: str  # What the person reads while it runs.
    params: type
    run: Callable
    allowed: Callable
    # For the task tools: their description depends on the person, and they need the conversation.
    describe: Callable | None = None
    in_conversation: bool = False


TOOLS = {}


def anyone(actor):
    return True


def with_any(*keys):
    return lambda actor: any(has_permission(actor, key) for key in keys)


def tool(description, *, step, params, allowed=anyone, describe=None, in_conversation=False):
    def register(function):
        name = function.__name__
        TOOLS[name] = Tool(name, description, step, params, function, allowed, describe, in_conversation)
        return function
    return register


def available(actor):
    return [item for item in TOOLS.values() if item.allowed(actor)]


def short(schema):
    """Without the titles and empty defaults that Pydantic adds. Every question pays for each word sent."""
    if isinstance(schema, list):
        return [short(part) for part in schema]
    if not isinstance(schema, dict):
        return schema
    return {key: {name: short(part) for name, part in value.items()} if key in ('properties', '$defs') else short(value)
            for key, value in schema.items() if key != 'title' and not (key == 'default' and value is None)}


def specification(item, actor):
    schema = short(item.params.model_json_schema())
    schema.setdefault('properties', {})
    return {'type': 'function', 'function': {'name': item.name, 'description': item.description + (item.describe(actor) if item.describe else ''), 'parameters': schema}}


def allowed_actor(user):
    """The person as they are now. Their access can have changed since the conversation started."""
    actor = current_actor(user)
    require_permission(actor, USE)
    return actor


def call(user, name, arguments, conversation_id=None):
    """Run one tool for one person. Never raises for what the AI got wrong: it is told, and can correct itself."""
    outcome, result = 'ok', None
    try:
        with rls_context(user.id):
            actor = allowed_actor(user)
            item = TOOLS.get(name)
            if item is None or not item.allowed(actor):
                raise HttpError(403, REFUSED)
            params = item.params.model_validate(arguments)
            result = item.run(actor, params, conversation_id) if item.in_conversation else item.run(actor, params)
    except ValidationError as error:
        problems = '; '.join(f"{'.'.join(map(str, problem['loc']))}: {problem['msg']}" for problem in error.errors())
        outcome, result = 'failed', Result({'error': f'Wrong input. {problems}'})
    except HttpError as error:
        hidden = error.status_code in (403, 404)
        outcome, result = ('refused', Result({'error': REFUSED})) if hidden else ('failed', Result({'error': error.message}))
    except Exception:
        # Without the arguments: they can hold names.
        logger.exception('Assistant tool %s failed', name if name in TOOLS else 'unknown')
        outcome, result = 'failed', Result({'error': FAILED})
    with rls_context(user.id):
        usage.log(user.id, name if name in TOOLS else 'unknown', outcome, result.record_id)
    return outcome, result


def as_text(data):
    return json.dumps(data, default=str, ensure_ascii=False)

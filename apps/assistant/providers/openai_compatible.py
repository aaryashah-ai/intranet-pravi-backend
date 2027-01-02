"""Chat completions as Gemini, Groq, OpenAI and many others offer them."""
import json
import logging
import time

import requests
from django.conf import settings

from apps.assistant.providers.base import Answer, Call, ProviderError
from apps.assistant.providers.connection import SESSION

logger = logging.getLogger(__name__)
UNAVAILABLE = 'The assistant cannot be reached now. Try again in a moment.'
BUSY = 'The assistant has reached its limit for now. Try again in a minute.'
SLOW = 'The AI took too long to answer.'
NO_CONNECTION = 'The internet connection to the AI is not working right now.'
MAX_TEXT = 20_000
LONGEST_WAIT = 25  # Seconds, when a provider says its limit is over soon.
TIME_TO_ANSWER = 8
LONGEST_SILENCE = 20  # Seconds without a word from the AI.


def send(body, deadline, other_first=False):
    """The first model that answers. When all have reached their limit, wait if one is free again soon."""
    models = [name.strip() for name in settings.AI_MODEL.split(',') if name.strip()]
    if other_first:
        models = models[1:] + models[:1]
    while True:
        waits, failed = [], None
        for model in models:
            # A summary needs little thought, and thinking costs more tokens than the answer. Other models can refuse this setting.
            effort = {'reasoning_effort': 'low'} if 'response_format' in body and 'gpt-oss' in model else {}
            try:
                response = post({**body, **effort, 'model': model}, deadline)
            except requests.ConnectTimeout:
                raise ProviderError(NO_CONNECTION) from None  # It was tried often enough, and every model is at the same address.
            except (requests.Timeout, requests.ConnectionError) as error:
                logger.warning('AI provider failed: %s for %s', type(error).__name__, model)
                failed = SLOW if isinstance(error, requests.Timeout) else UNAVAILABLE
            else:
                if response.status_code == 200:
                    return response
                response.close()
                # Only the number: the text of an error can repeat the question.
                logger.warning('AI provider answered %s for %s', response.status_code, model)
                if response.status_code in (401, 403):  # The key is wrong, for every model.
                    raise ProviderError(UNAVAILABLE)
                if response.status_code == 429:
                    waits.append(seconds(response.headers.get('retry-after')))
                else:
                    failed = UNAVAILABLE
            if time.monotonic() + TIME_TO_ANSWER > deadline:
                break
        if not waits:
            raise ProviderError(failed)
        wait = min(waits) + 1
        if wait > LONGEST_WAIT or time.monotonic() + wait + TIME_TO_ANSWER > deadline:
            raise ProviderError(BUSY)
        time.sleep(wait)


def post(body, deadline):
    return SESSION.post(
        f'{settings.AI_BASE_URL}/chat/completions', json=body, stream=True, allow_redirects=False,
        headers={'Authorization': f'Bearer {settings.AI_API_KEY}'},
        timeout=max(2, min(LONGEST_SILENCE, deadline - time.monotonic())))


def seconds(text):
    try:
        return max(0, float(text))
    except (TypeError, ValueError):
        return LONGEST_WAIT  # Not said, so do not wait.


def stream(messages, tools=(), *, deadline, as_json=False, again=True):
    """Yields pieces of text, and at the end the whole Answer."""
    body = {'messages': messages, 'stream': True, 'stream_options': {'include_usage': True}}
    if tools:
        body |= {'tools': tools, 'tool_choice': 'auto'}
    if as_json:
        body['response_format'] = {'type': 'json_object'}
    answer, calls = Answer(), {}
    try:
        with send(body, deadline, other_first=not again) as response:
            lines = response.iter_lines()
            for line in lines:
                if time.monotonic() > deadline:
                    raise ProviderError(SLOW)
                if not line.startswith(b'data:'):
                    continue
                payload = line[5:].strip()
                if payload == b'[DONE]':
                    finish(lines)
                    break
                chunk = json.loads(payload)
                if chunk.get('error'):  # Groq says here that the AI called a tool wrongly. Mostly another model gets it right.
                    logger.warning('AI provider stopped with an error')
                    if not again or answer.text:
                        raise ProviderError(UNAVAILABLE)
                    yield from stream(messages, tools, deadline=deadline, as_json=as_json, again=False)
                    return
                if usage := chunk.get('usage'):
                    answer.sent, answer.received = usage.get('prompt_tokens') or 0, usage.get('completion_tokens') or 0
                for choice in chunk.get('choices') or []:
                    delta = choice.get('delta') or {}
                    if text := delta.get('content'):
                        answer.text += text
                        if len(answer.text) > MAX_TEXT:
                            raise ProviderError(SLOW)
                        yield text
                    for part in delta.get('tool_calls') or []:
                        add_part(calls, part)
    except ProviderError:
        raise
    except requests.Timeout as error:
        raise ProviderError(SLOW) from error
    except (requests.RequestException, ValueError, AttributeError, TypeError) as error:
        logger.warning('AI provider failed: %s', type(error).__name__)
        raise ProviderError(UNAVAILABLE) from None
    answer.calls = [Call(raw['id'], raw['function']['name'], raw['function']['arguments'], raw) for raw in calls.values()]
    yield answer


def finish(lines):
    """A connection is only used again when everything was read."""
    try:
        for _ in lines:
            pass
    except requests.RequestException:
        pass  # The answer is complete.


def add_part(calls, part):
    """Calls come in pieces. Gemini sends them whole and all with the same number, so a new id is a new call."""
    index = part.get('index', 0)
    if part.get('id') and index in calls and calls[index]['id'] != part['id']:
        index = max(calls) + 1
    known = calls.setdefault(index, {'id': '', 'type': 'function', 'function': {'name': '', 'arguments': ''}})
    known['id'] = known['id'] or part.get('id') or f'call_{index}'
    function = part.get('function') or {}
    known['function']['name'] += function.get('name') or ''
    known['function']['arguments'] += function.get('arguments') or ''
    for key, value in part.items():  # Gemini wants its thought signature back.
        if key not in ('index', 'id', 'type', 'function'):
            known[key] = value

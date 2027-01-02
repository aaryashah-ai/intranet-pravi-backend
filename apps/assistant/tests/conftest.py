import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from apps.assistant.providers.base import Answer, Call, ProviderError
from apps.common.db.queries import execute, fetch_one
from apps.recruitment.tests.conftest import (  # noqa: F401
    admin, bot, department, form, intake_settings, make_job, manager, pdf, staff, submit,
)
from apps.recruitment.tests.test_interviews import setup_interviews  # noqa: F401

URL = '/api/v1/ai/'
USE = 'ai.use'


@pytest.fixture(autouse=True)
def switched_on(settings):
    settings.AI_API_KEY, settings.AI_QUESTIONS_PER_DAY = 'test-key', 30
    settings.AI_SEND_RESUMES = settings.AI_SEND_FEEDBACK = True
    settings.AI_SEND_CONFIDENTIAL_FEEDBACK = False


@pytest.fixture
def person(staff):  # noqa: F811
    """Somebody with an employee record, a name, and exactly these permissions besides the assistant."""
    def make(name, *permissions, role='employee', use=True, manager_id=None, balance=0):
        actor, client = staff(role=role, permissions={*permissions, *([USE] if use else [])})
        execute('UPDATE users SET name=%s WHERE id=%s', (name, actor.id))
        employee_id = fetch_one("INSERT INTO employees (user_id,job_title,joined_on,manager_id) VALUES (%s,'Analyst','2020-01-01',%s) RETURNING id",
                                (actor.id, manager_id))['id']
        if balance:
            execute("INSERT INTO leave_entries (employee_id,days,kind,note,created_by) VALUES (%s,%s,'correction','Opening',%s)",
                    (employee_id, balance, actor.id))
        return SimpleNamespace(actor=actor, client=client, employee_id=employee_id, name=name)
    return make


class Script:
    """Plays the AI: gives the prepared answers in order, and keeps everything it was sent."""
    def __init__(self):
        self.turns, self.seen, self.tools = [], [], []

    def use(self, name, **arguments):
        raw = {'id': f'call_{uuid4().hex[:6]}', 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(arguments, default=str)}}
        self.turns.append(Answer(calls=[Call(raw['id'], name, raw['function']['arguments'], raw)], sent=10, received=5))
        return self

    def say(self, text):
        self.turns.append(Answer(text, sent=10, received=5))
        return self

    def fail(self, message):
        self.turns.append(ProviderError(message))
        return self

    def stream(self, messages, tools=(), *, deadline, as_json=False):
        self.seen.append(json.dumps(messages, default=str, ensure_ascii=False))
        self.tools.append({item['function']['name'] for item in tools})
        turn = self.turns.pop(0) if self.turns else Answer('Done.')
        if isinstance(turn, Exception):
            raise turn
        if turn.text:
            yield turn.text
        yield turn

    @property
    def everything_sent(self):
        return '\n'.join(self.seen)


@pytest.fixture
def ai(monkeypatch):
    script = Script()
    monkeypatch.setattr('apps.assistant.services.chat.provider', lambda: script)
    return script


def ask(client, message='', **payload):
    """All events of one question, as (kind, data)."""
    body = {'message': message, **payload} if message else payload
    response = client.post(URL + 'chat/', body, content_type='application/json')
    assert response.status_code == 200, response.content
    text = b''.join(response.streaming_content).decode()
    return [(block.split('\n')[0][7:], json.loads(block.split('\n')[1][6:])) for block in text.strip().split('\n\n')]


def only(events, kind):
    return [data for name, data in events if name == kind]


def begin(client, task, **details):
    response = client.post(URL + 'tasks/', {'task': task, 'details': details}, content_type='application/json')
    assert response.status_code == 201, response.content
    return response.json()['card']


def reply(client, card, key, value):
    response = client.patch(f"{URL}drafts/{card['id']}/", {'key': key, 'value': value}, content_type='application/json')
    assert response.status_code == 200, response.content
    return response.json()


def confirm(client, card, **changes):
    payload = {'version': card['version'], 'check': card['confirm']['check'], **changes}
    return client.post(f"{URL}drafts/{card['id']}/confirm/", payload, content_type='application/json')

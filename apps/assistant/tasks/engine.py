"""Tasks: ask for what is missing, show everything, and do it only when the person confirms.

Nothing here trusts the AI or the browser. Every answer is checked again against what this person may choose, each time the
card is shown and once more when it is confirmed. The change itself is made by the same service as on the page.
"""
import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field

from ninja.errors import HttpError

from apps.assistant.queries import conversations as drafts
from apps.assistant.queries import usage
from apps.assistant.tasks.fields import SHOWN
from apps.assistant.tools.registry import REFUSED, allowed_actor, anyone
from apps.people.services.common import write_transaction

STALE = 'Something changed since this was shown. Check it again.'


class AskAgain(Exception):
    """Raised by a preview when another answer to one question would make it possible."""
    def __init__(self, key, message):
        super().__init__(message)
        self.key, self.message = key, message


@dataclass
class Preview:
    rows: list = field(default_factory=list)  # (label, value) next to the answers.
    warnings: list = field(default_factory=list)
    state: dict = field(default_factory=dict)  # What the service needs to know was seen, such as a revision.


@dataclass
class Done:
    message: str
    href: str
    changed: str  # Which data the page has to load again: "leave" or "recruitment".
    application_id: object = None


@dataclass(frozen=True)
class Task:
    key: str
    title: str
    button: str
    fields: tuple
    run: Callable  # (actor, draft id, answers, state) -> Done
    nothing: str  # When the first question has no options.
    about: str  # For the AI.
    preview: Callable = lambda actor, values: Preview()
    allowed: Callable = anyone
    understand: Callable = lambda said: said  # Puts right what people say in their own words, such as "half day".
    danger: bool = False

    def field(self, key):
        return next((item for item in self.fields if item.key == key), None)


TASKS = {}


def register(*tasks):
    TASKS.update({task.key: task for task in tasks})


def task_for(actor, key):
    task = TASKS.get(key)
    if task is None or not task.allowed(actor):
        raise HttpError(403, REFUSED)
    return task


def settle(actor, task, values):
    """Check the answers in order, up to the first question that is still open.

    values: "set" are answers, "said" is what the AI understood and still has to be found in our data, "ask" is a question
    the person wants to answer again.
    """
    kept, said, ask = dict(values.get('set', {})), dict(values.get('said', {})), values.get('ask')
    clean, filled, note = {}, [], ''
    for item in task.fields:
        if not item.when(clean) or (item.skip and not item.find(actor, clean)):
            continue
        value, options, unclear = kept.get(item.key), None, ''
        if value is None and item.key in said:
            options = item.read(actor, clean, said[item.key])
            if len(options) == 1:
                value, options = options[0]['value'], None
            else:
                unclear = item.several.format(said[item.key]) if options else f'Nothing fits “{said[item.key]}”.'
                note = f'{note} {unclear}'.strip()
        # Not when something else was said: "40 minutes" must not quietly become an hour.
        if value is None and item.default and not options and (item.key not in said or len(item.find(actor, clean)) == 1):
            value = item.default(actor, clean)
        if value is not None and item.key != ask:
            try:
                clean[item.key], label = item.check(actor, clean, value)
                filled.append({'key': item.key, 'label': item.label, 'value': label, 'kind': item.kind})
                continue
            except HttpError as error:
                unclear = error.message
        return {'clean': clean, 'filled': filled, 'open': item, 'options': options or None, 'note': unclear, 'preview': None}
    try:
        return {'clean': clean, 'filled': filled, 'open': None, 'options': None, 'note': note, 'preview': task.preview(actor, clean)}
    except AskAgain as again:
        return {'clean': clean, 'filled': [row for row in filled if row['key'] != again.key], 'open': task.field(again.key),
                'options': None, 'note': again.message, 'preview': None}
    except HttpError as error:  # Not possible now, whatever they answer. The card says why.
        return {'clean': clean, 'filled': filled, 'open': None, 'options': None, 'note': error.message, 'preview': None}


def fingerprint(settled):
    """Of everything on the confirmation card, so that nothing else can be confirmed than what was shown."""
    preview = settled['preview']
    shown = [settled['clean'], settled['filled'], preview.rows, preview.warnings, preview.state]
    return hashlib.sha256(json.dumps(shown, sort_keys=True, default=str).encode()).hexdigest()


def closed_card(row):
    task = TASKS.get(row['task'])
    done = row['values'].get('done') or {}
    return {'type': 'task', 'id': str(row['id']), 'task': row['task'], 'title': task.title if task else 'Task', 'status': row['status'],
            'version': row['version'], 'filled': done.get('filled', []), 'question': None, 'confirm': None, 'note': '',
            'result': {key: done.get(key) for key in ('message', 'href', 'changed', 'application_id')} if done else None}


def card(actor, row, note=''):
    """The draft as it is now. Also for old conversations, so it never shows what the person may no longer see."""
    if row['status'] != 'open':
        return closed_card(row)
    task = task_for(actor, row['task'])
    settled = settle(actor, task, row['values'])
    question, confirm = None, None
    if item := settled['open']:
        options = settled['options'] or item.find(actor, settled['clean'])
        question = {'key': item.key, 'label': item.label, 'question': item.question, 'kind': item.kind, 'most': item.most, 'skip': item.skip,
                    'options': options[:SHOWN], 'more': len(options) > SHOWN or (settled['options'] is not None and bool(item.several))}
    elif preview := settled['preview']:
        confirm = {'button': task.button, 'danger': task.danger, 'warnings': preview.warnings, 'check': fingerprint(settled),
                   'rows': [{'label': label, 'value': value} for label, value in preview.rows]}
    return {**closed_card(row), 'filled': settled['filled'], 'question': question, 'confirm': confirm, 'note': note or settled['note']}


def start(actor, conversation_id, key, said):
    task = task_for(actor, key)
    if (first := task.fields[0]).kind == 'choice' and not first.find(actor, {}):
        raise HttpError(409, task.nothing)
    known = {item.key for item in task.fields}
    drafts.close_others(actor.id, conversation_id)  # One task at a time, so "make it 3 pm" is about this one.
    said = task.understand({name: str(value)[:2000] for name, value in said.items() if name in known and str(value).strip()})
    row = drafts.create_draft(actor.id, conversation_id, key, {'said': said})
    return card(actor, row)


def opened(actor, draft_id):
    row = drafts.draft(actor.id, draft_id, lock=True)
    if row is None:
        raise HttpError(404, 'This task no longer exists')
    return row


def answer(actor, draft_id, key, value):
    """An answer from the card. None asks that question again."""
    row = opened(actor, draft_id)
    if row['status'] != 'open':
        return closed_card(row)
    task, values = task_for(actor, row['task']), row['values']
    if task.field(key) is None:
        raise HttpError(400, 'This task has no such question')
    chosen, said = {**values.get('set', {}), key: value}, {name: text for name, text in values.get('said', {}).items() if name != key}
    if value is None:
        chosen.pop(key)
    # A wrong answer stays in the draft only as a question: settle() asks again and says why.
    row = drafts.save_draft(row, {'set': chosen, 'said': said, 'ask': key if value is None else None})
    return card(actor, row)


def change(actor, conversation_id, said):
    """What the person typed in the chat about the open task."""
    row = drafts.open_draft(actor.id, conversation_id)
    if row is None:
        raise HttpError(409, 'There is no open task. Start one')
    task, values = task_for(actor, row['task']), row['values']
    said = task.understand({key: str(value)[:2000] for key, value in said.items() if task.field(key) and str(value).strip()})
    row = drafts.save_draft(row, {'set': {key: value for key, value in values.get('set', {}).items() if key not in said},
                                  'said': {**values.get('said', {}), **said}})
    return card(actor, row)


def find_options(actor, draft_id, key, search):
    row = opened(actor, draft_id)
    task = task_for(actor, row['task'])
    item = task.field(key)
    if row['status'] != 'open' or item is None:
        return []
    return item.find(actor, settle(actor, task, row['values'])['clean'], search)[:SHOWN]


def cancel(actor, draft_id):
    row = opened(actor, draft_id)
    if row['status'] == 'open':
        drafts.close_draft(row, 'cancelled')
    return closed_card(drafts.draft(actor.id, draft_id))


@write_transaction
def _confirm(actor, draft_id, version, check):
    actor = allowed_actor(actor)
    row = opened(actor, draft_id)
    if row['status'] != 'open':  # Also the second click of a double click.
        return closed_card(row)
    task = task_for(actor, row['task'])
    settled = settle(actor, task, row['values'])
    if settled['preview'] is None or row['version'] != version or fingerprint(settled) != check:
        return card(actor, row, STALE if settled['preview'] else '')
    done = task.run(actor, row['id'], settled['clean'], settled['preview'].state)
    values = {'done': {'message': done.message, 'href': done.href, 'changed': done.changed, 'filled': settled['filled'],
                       'application_id': done.application_id and str(done.application_id)}}
    row = drafts.save_draft(row, values)
    drafts.close_draft(row, 'done')
    usage.log(actor.id, f'confirm:{task.key}', 'ok', done.application_id)
    return closed_card({**row, 'status': 'done'})


def confirm(actor, draft_id, version, check):
    """The change and the closed draft are saved together, or not at all."""
    try:
        return _confirm(actor, draft_id, version, check)
    except HttpError as error:
        actor = allowed_actor(actor)
        row = opened(actor, draft_id)
        task_for(actor, row['task'])
        usage.log(actor.id, f"confirm:{row['task']}", 'refused' if error.status_code == 403 else 'failed')
        return card(actor, row, error.message)

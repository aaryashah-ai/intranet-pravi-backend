"""The questions a task can ask. The options always come from our data, never from the AI."""
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, time

from ninja.errors import HttpError

from apps.assistant.tools.people import named
from apps.assistant.tools.words import clock, day, said_day, said_time
from apps.people.services.common import today

SHOWN = 20
NOBODY = {'nobody', 'no one', 'none', 'no', 'nobody else', 'no one else'}
MAX_TEXT = 2000


def option(value, label, note=''):
    return {'value': str(value), 'label': label, 'note': note}


@dataclass(frozen=True)
class Field:
    """`check` and `options` get the person, the answers so far, and the value or the search text."""
    key: str
    label: str
    question: str
    default: Callable | None = None  # (actor, values) -> value
    when: Callable = lambda values: True
    several: str = 'More than one fits “{}”.'  # Said when they were not clear. Empty when the question says enough.
    skip: str = ''  # The button for choosing nothing. Such a question is only asked while there is something to choose.
    kind = ''
    most = 1

    def find(self, actor, values, search=''):
        return []

    def read(self, actor, values, text):
        """What somebody said in the chat, as options. One option is an answer, more are a question."""
        return []

    def check(self, actor, values, value):
        """The value to keep and how to show it. Raises HttpError when it is not possible."""
        raise NotImplementedError


@dataclass(frozen=True)
class Choice(Field):
    options: Callable = None  # (actor, values) -> every option this person may choose
    most: int = 1
    kind = 'choice'

    def find(self, actor, values, search=''):
        return named(self.options(actor, values), search, 'label')

    def read(self, actor, values, text):
        if self.skip and text.strip(' .').casefold() in NOBODY:
            return [{'value': [], 'label': self.skip}]
        everything = self.options(actor, values)
        if self.most == 1:
            return [item for item in everything if item['value'] == text] or named(everything, text, 'label')
        found = [named(everything, part, 'label') for part in re.split(r',|&|\band\b', text) if part.strip()]
        if found and all(len(part) == 1 for part in found):
            return [{'value': [part[0]['value'] for part in found], 'label': ''}]
        return [item for part in found for item in part]

    def check(self, actor, values, value):
        chosen = value if isinstance(value, list) else [value]
        if self.skip and not chosen:
            return [], self.skip
        known = {item['value']: item for item in self.options(actor, values)}
        if not chosen or len(chosen) > self.most or len(set(map(str, chosen))) != len(chosen) or any(str(item) not in known for item in chosen):
            raise HttpError(409, f'Choose again: {self.label.lower()}')
        kept = [str(item) for item in chosen]
        return (kept if self.most > 1 else kept[0]), ', '.join(known[item]['label'] for item in kept)


@dataclass(frozen=True)
class Day(Field):
    suggest: Callable = lambda actor, values: []  # -> options
    allow: Callable = lambda actor, values, value: None  # Raises when the day is not possible.
    kind = 'date'

    def find(self, actor, values, search=''):
        return self.suggest(actor, values)

    def read(self, actor, values, text):
        return [{'value': said_day(text, today()), 'label': text}]

    def check(self, actor, values, value):
        try:
            chosen = date.fromisoformat(str(value))
        except ValueError as error:
            raise HttpError(400, 'Choose a day from the calendar') from error
        self.allow(actor, values, chosen)
        return chosen.isoformat(), day(chosen)


@dataclass(frozen=True)
class Clock(Field):
    suggest: Callable = lambda actor, values: []
    allow: Callable = lambda actor, values, value: None
    kind = 'time'

    def find(self, actor, values, search=''):
        return self.suggest(actor, values)

    def read(self, actor, values, text):
        return [{'value': said_time(text), 'label': text}]

    def check(self, actor, values, value):
        try:
            chosen = time.fromisoformat(str(value)).replace(second=0, microsecond=0, tzinfo=None)
        except ValueError as error:
            raise HttpError(400, 'Choose a time, such as 15:00') from error
        self.allow(actor, values, chosen)
        return f'{chosen:%H:%M}', clock(chosen)


@dataclass(frozen=True)
class Text(Field):
    """Written by the person. What they write on the card never goes to the AI."""
    kind = 'text'

    def read(self, actor, values, text):
        return [{'value': text, 'label': text}]

    def check(self, actor, values, value):
        text = str(value).strip()
        if not text or len(text) > MAX_TEXT or '\x00' in text:
            raise HttpError(400, f'Write 1 to {MAX_TEXT} characters')
        return text, text

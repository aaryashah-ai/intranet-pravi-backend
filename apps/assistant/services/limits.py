"""The server answers 8 requests at a time for the whole company. Waiting for an AI must not take them all."""
from threading import BoundedSemaphore

from django.conf import settings
from ninja.errors import HttpError

from apps.assistant.queries import usage
from apps.people.services.common import today

AT_ONCE = BoundedSemaphore(2)  # For each worker, which has 4 threads.
PER_MINUTE = 8
ROUNDS = 5
SECONDS = 45


def enabled():
    return bool(settings.AI_API_KEY)


def left(user_id):
    return max(0, settings.AI_QUESTIONS_PER_DAY - usage.used(user_id, today()))


def take(user_id):
    if usage.this_minute(user_id, today()) >= PER_MINUTE:
        raise HttpError(429, 'That is a lot of questions. Wait a minute.')
    if usage.take_question(user_id, today(), settings.AI_QUESTIONS_PER_DAY) is None:
        raise HttpError(429, 'You have used all questions of today. Buttons and cards still work.')

"""A few things to ask, shown before the first question. Made without AI."""
from apps.assistant.tools import every  # noqa: F401
from apps.assistant.tools.registry import TOOLS

QUESTIONS = (
    ('my_todo', 'What is my pending work?'), ('leave_balance', 'How much leave do I have left?'),
    ('start_task', 'I want to apply for leave'), ('list_interviews', 'Which interviews are booked this week?'),
)


def suggestions(actor):
    return [text for name, text in QUESTIONS if TOOLS[name].allowed(actor)]

"""An assistant without AI, for tests and for trying the pages without a key. Only with DEBUG and AI_API_KEY=fake.

It picks a tool by words in the question, so it shows how things work, not how well an AI understands.
"""
import json

from apps.assistant.providers.base import Answer, Call

WORDS = (
    (('schedule', 'set up', 'book'), 'start_task', {'task': 'schedule_interview'}),
    (('move', 'reschedule'), 'start_task', {'task': 'move_interview'}),
    (('apply', 'ask for leave', 'take leave', 'day off'), 'start_task', {'task': 'apply_leave'}),
    (('approve', 'decide'), 'start_task', {'task': 'decide_leave'}),
    (('balance', 'how much leave'), 'leave_balance', {}),
    (('team',), 'leave_history', {'whose': 'team'}),
    (('history', 'my leave'), 'leave_history', {}),
    (('long weekend',), 'plan_time_off', {'leave_days': 1}),
    (('stuck', 'pipeline', 'how many'), 'pipeline', {}),
    (('candidate',), 'find_candidates', {}),
    (('to do', 'to-do', 'waiting'), 'my_todo', {}),
)


def stream(messages, tools=(), *, deadline, as_json=False):
    if as_json:
        made_up = {'text': 'This is a made-up summary point.', 'source': 'S1'}
        yield Answer(json.dumps({'points': [{'heading': 'Example', **made_up}], 'positives': [made_up], 'negatives': [made_up]}),
                     sent=1, received=1)
        return
    last = messages[-1]
    offered = {item['function']['name'] for item in tools}
    if last['role'] == 'user':
        question = last['content'].lower()
        for words, name, arguments in WORDS:
            if name in offered and any(word in question for word in words):
                raw = {'id': 'call_1', 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(arguments)}}
                yield Answer(calls=[Call('call_1', name, raw['function']['arguments'], raw)], sent=1, received=1)
                return
        text = 'I am the test version without AI. Try "my to-do list", "schedule an interview" or "leave balance".'
    else:
        text = 'Here is what I found.' if 'error' not in last['content'] else 'That is not available to you.'
    for word in text.split(' '):
        yield word + ' '
    yield Answer(text, sent=1, received=1)

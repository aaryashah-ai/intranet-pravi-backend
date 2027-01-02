"""Cards: what is asked, what is filled in, and that only a confirmed card does something."""
from datetime import timedelta

import pytest

from apps.common import permissions as P
from apps.assistant.tests.conftest import URL, ask, begin, confirm, only, reply
from apps.common.db.queries import execute, fetch_one
from apps.hrms.services.leave_rules import today_ist
from apps.recruitment.tests.test_interviews import finish, schedule, step, to_schedule

pytestmark = pytest.mark.django_db


def weekday(offset):
    day = today_ist() + timedelta(days=offset)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return day


@pytest.fixture
def scene(person, submit, admin):
    _, application = submit(full_name='Asha Rao')
    to_schedule(application)
    rounds = {'rounds': [{'name': 'Technical', 'questions': []}], 'reminder_time': '09:00'}
    assert admin[1].put('/api/v1/recruitment/settings/interviews/', rounds, content_type='application/json').status_code == 200
    return {'application': application, 'hr': person('HR', 'interviews.schedule', 'candidates.manage'),
            'prahar': person('Prahar Shah', 'interviews.take'), 'neha': person('Neha Iyer', 'interviews.take')}


def count(table):
    return fetch_one(f'SELECT COUNT(*) AS n FROM {table}')['n']


def book(scene, day=None, **details):
    return begin(scene['hr'].client, 'schedule_interview', **{'candidate': 'asha', 'interviewers': 'Prahar', 'day': str(day or weekday(5)), 'time': '15:00', **details})


def test_an_interview_from_one_sentence(scene, ai):
    day = weekday(5)
    ai.use('start_task', task='schedule_interview', details={'candidate': 'Asha', 'interviewers': 'Prahar and Neha', 'day': str(day)}).say('Choose a time.')
    events = ask(scene['hr'].client, 'Set up an interview for Asha with Prahar and Neha')
    card = only(events, 'card')[0]
    assert {row['key']: row['value'] for row in card['filled']}['interviewers'] == 'Prahar Shah, Neha Iyer'
    assert card['question']['key'] == 'time' and card['confirm'] is None and count('interviews') == 0
    assert str(scene['prahar'].employee_id) not in ai.everything_sent
    sent = len(ai.seen)
    card = reply(scene['hr'].client, card, 'time', '15:00')
    assert card['confirm']['button'] == 'Book interview' and count('interviews') == 0
    done = confirm(scene['hr'].client, card).json()
    assert done['status'] == 'done' and done['result']['changed'] == 'recruitment' and len(ai.seen) == sent  # No AI for clicks.
    assert count('interviews') == 1 and step(scene['application']) == 'scheduled' and count('interview_panel') == 2
    # A second click, and a new try with the same card, change nothing.
    assert confirm(scene['hr'].client, card).json()['status'] == 'done' and count('interviews') == 1


def test_unclear_names_become_a_question(scene, person, ai):
    person('Prahar Mehta', 'interviews.take')
    card = book(scene)
    assert card['question']['key'] == 'interviewers' and 'More than one' in card['note']
    assert {item['label'] for item in card['question']['options']} == {'Prahar Shah', 'Prahar Mehta'}
    card = book(scene, interviewers='Zoe')
    assert 'Nothing fits' in card['note'] and len(card['question']['options']) == 3
    found = scene['hr'].client.get(f"{URL}drafts/{card['id']}/options/", {'key': 'interviewers', 'search': 'neha'}).json()
    assert [item['label'] for item in found] == ['Neha Iyer']


def test_a_busy_interviewer_is_not_offered_and_cannot_be_booked(scene, submit):
    day = weekday(5)
    assert confirm(scene['hr'].client, book(scene, day)).json()['status'] == 'done'
    _, other = submit(full_name='Ravi Jain', email='ravi@example.test')
    to_schedule(other)
    card = book(scene, day, candidate='Ravi', time='15:30')
    assert card['question']['key'] == 'time' and 'already has an interview' in card['note']
    times = {item['value'] for item in card['question']['options']}
    assert times and not times & {'14:30', '15:00', '15:30'}
    assert reply(scene['hr'].client, card, 'time', '16:00')['confirm']


def test_only_what_was_shown_can_be_confirmed(scene):
    client, card = scene['hr'].client, book(scene)
    changed = reply(client, card, 'minutes', '30')
    answer = confirm(client, card).json()  # The old card, still open in another tab.
    assert answer['status'] == 'open' and 'changed' in answer['note'] and count('interviews') == 0
    assert confirm(client, changed, check='0' * 64).json()['status'] == 'open'
    # Somebody else moved the candidate on.
    execute("UPDATE applications SET step='on_hold',round=NULL WHERE id=%s", (scene['application']['id'],))
    answer = confirm(client, changed).json()
    assert answer['status'] == 'open' and answer['question']['key'] == 'candidate' and count('interviews') == 0


def test_a_permission_lost_between_card_and_confirm(scene):
    card = book(scene)
    execute("DELETE FROM user_permissions WHERE user_id=%s AND permission_id IN (SELECT id FROM permissions WHERE key=ANY(%s))", (scene['hr'].actor.id, list(P.expand(['interviews.schedule']))))
    assert confirm(scene['hr'].client, card).status_code == 403 and count('interviews') == 0


def test_answers_can_be_changed_by_button_and_by_typing(scene, ai):
    client = scene['hr'].client
    ai.use('start_task', task='schedule_interview', details={'candidate': 'Asha', 'interviewers': 'Neha',
                                                             'day': str(weekday(5)), 'time': '11:00'})
    events = ask(client, 'Interview for Asha')
    card, conversation = only(events, 'card')[0], only(events, 'start')[0]['conversation_id']
    asked = reply(client, card, 'time', None)
    assert asked['question']['key'] == 'time'
    assert reply(client, asked, 'time', '25:99')['note'] == 'Choose a time, such as 15:00'
    ai.use('change_task', details={'time': '15:00'})
    card = only(ask(client, 'make it 3 pm', conversation_id=conversation), 'card')[0]
    assert {row['key']: row['value'] for row in card['filled']}['time'] == '3:00 pm' and card['confirm']
    assert '[Task card schedule_interview: open]' in ai.seen[-1]
    opened = client.get(URL + 'conversation/').json()['messages']
    assert opened[-1]['cards'][0]['confirm'] and opened[0]['text'] == 'Interview for Asha'
    assert client.delete(f"{URL}drafts/{card['id']}/").json()['status'] == 'cancelled'
    assert confirm(client, card).json()['status'] == 'cancelled' and count('interviews') == 0


def test_move_cancel_and_confirm_an_interview(scene):
    client = scene['hr'].client
    confirm(client, book(scene))
    card = begin(client, 'move_interview', interview='Asha', day=str(weekday(8)), time='12:00', reason='Panel is travelling')
    assert confirm(client, card).json()['status'] == 'done'
    assert fetch_one('SELECT revision FROM interviews')['revision'] == 2
    card = begin(client, 'cancel_interview', interview='Asha', reason='Not needed')
    assert card['confirm']['danger'] and confirm(client, card).json()['status'] == 'done'
    assert step(scene['application']) == 'schedule_pending'
    confirm(client, book(scene))
    finish(fetch_one("SELECT id FROM interviews WHERE status='scheduled'"))
    card = begin(scene['prahar'].client, 'confirm_interview', interview='Asha', held='no')
    assert card['question']['key'] == 'reason'
    assert confirm(scene['prahar'].client, reply(scene['prahar'].client, card, 'reason', 'No show')).json()['status'] == 'done'
    # Moving one is for people who schedule, taking part is not enough.
    assert scene['prahar'].client.post(URL + 'tasks/', {'task': 'move_interview'}, content_type='application/json').status_code == 403


def test_warnings_for_leave_and_weekends(scene):
    saturday = today_ist() + timedelta(days=(5 - today_ist().weekday()) % 7 + 7)
    assert any('weekend' in text for text in book(scene, saturday)['confirm']['warnings'])
    assert any('working hours' in text for text in book(scene, time='21:00')['confirm']['warnings'])


def test_leave_from_asking_to_the_decision(person, ai):
    boss = person('Boss')
    member = person('Member', manager_id=boss.employee_id, balance=1)
    first = weekday(20)
    while first.weekday() != 1:
        first += timedelta(days=1)
    ai.use('start_task', task='apply_leave', details={'from_day': str(first), 'to_day': str(first + timedelta(days=1))}).say('One more thing.')
    card = only(ask(member.client, 'Leave on Tuesday and Wednesday'), 'card')[0]
    assert card['question']['key'] == 'reason'
    card = reply(member.client, card, 'reason', 'A private matter')
    assert '1 day will be unpaid' in card['confirm']['warnings'][0] and {'label': 'Approver', 'value': 'Boss'} in card['confirm']['rows']
    assert count('leave_requests') == 0
    assert confirm(member.client, card).json()['result']['message'] == 'Your request is sent.'
    ai.say('Sent already.')
    ask(member.client, 'And now?', conversation_id=member.client.get(URL + 'conversation/').json()['id'])
    assert 'private matter' not in ai.everything_sent
    again = begin(member.client, 'apply_leave', from_day=str(first), to_day=str(first), reason='Twice')
    assert again['question']['key'] == 'from_day' and 'already have leave' in again['note']
    card = begin(boss.client, 'decide_leave', request='Member', decision='refuse')
    assert card['question']['key'] == 'note'
    card = reply(boss.client, card, 'decision', 'approve')
    assert {'label': 'Reason given', 'value': 'A private matter'} in card['confirm']['rows']
    assert confirm(boss.client, card).json()['result']['message'] == 'The leave is approved.'
    card = begin(member.client, 'withdraw_leave', reason='Plans changed')
    card = reply(member.client, card, 'request', card['question']['options'][0]['value'])
    assert confirm(member.client, card).json()['status'] == 'done' and count('leave_withdrawals') == 1


def test_leave_asks_who_else_to_tell(person):
    boss, asha, ravi = person('Boss'), person('Asha Rao'), person('Ravi Shah')
    member, day = person('Member', manager_id=boss.employee_id, balance=5), str(weekday(20))
    card = begin(member.client, 'apply_leave', from_day=day, to_day=day, reason='Trip')
    question = card['question']
    assert (question['key'], question['skip'], card['confirm']) == ('tell', 'Nobody else', None)
    assert [item['label'] for item in question['options']] == ['Asha Rao', 'Ravi Shah']  # Not the approver, and not themselves.
    assert reply(member.client, card, 'tell', [str(boss.employee_id)])['question']['key'] == 'tell'
    nobody = reply(member.client, card, 'tell', [])
    assert nobody['confirm'] and nobody['filled'][-1]['value'] == 'Nobody else'
    card = reply(member.client, card, 'tell', [str(asha.employee_id), str(ravi.employee_id)])
    assert card['filled'][-1]['value'] == 'Asha Rao, Ravi Shah'
    assert confirm(member.client, card).json()['status'] == 'done' and count('leave_request_cc') == 2
    later = str(weekday(30))
    said = begin(member.client, 'apply_leave', from_day=later, to_day=later, reason='Trip', tell='Asha and Ravi')
    assert said['confirm'] and said['filled'][-1]['value'] == 'Asha Rao, Ravi Shah'
    assert begin(member.client, 'apply_leave', from_day=later, to_day=later, reason='Trip', tell='No one')['filled'][-1]['value'] == 'Nobody else'


def test_refuse_and_cancel_leave(person):
    boss = person('Boss')
    member = person('Member', manager_id=boss.employee_id, balance=9)
    for offset in (20, 30):
        confirm(member.client, begin(member.client, 'apply_leave', from_day=str(weekday(offset)), to_day=str(weekday(offset)), reason='Trip', part='first half'))
    card = begin(boss.client, 'decide_leave', decision='refuse', note='Too busy')
    assert len(card['question']['options']) == 2
    assert confirm(boss.client, reply(boss.client, card, 'request', card['question']['options'][0]['value'])).json()['status'] == 'done'
    card = begin(member.client, 'cancel_leave')
    card = reply(member.client, card, 'request', card['question']['options'][0]['value'])
    assert confirm(member.client, card).json()['status'] == 'done'
    assert {fetch_one(f"SELECT COUNT(*) AS n FROM leave_requests WHERE status='{status}'")['n'] for status in ('rejected', 'cancelled')} == {1}
    for task in ('cancel_leave', 'withdraw_leave', 'decide_leave'):
        response = member.client.post(URL + 'tasks/', {'task': task}, content_type='application/json')
        assert response.status_code == 409, task


def test_impossible_days_are_asked_again(person):
    member = person('Member', balance=5)
    assert 'Leave can start from' in begin(member.client, 'apply_leave', from_day='2020-01-01')['note']
    day = weekday(20)
    assert 'before the first' in begin(member.client, 'apply_leave', from_day=str(day), to_day=str(day - timedelta(days=1)))['note']
    assert '366' in begin(member.client, 'apply_leave', from_day=str(day), to_day=str(day + timedelta(days=500)))['note']
    assert 'calendar' in begin(member.client, 'apply_leave', from_day='next week')['note']


def test_a_task_that_is_not_possible_says_why(person):
    alone = person('Nobody Above', balance=5)
    card = begin(alone.client, 'apply_leave', from_day=str(weekday(20)), to_day=str(weekday(20)), reason='Trip')
    assert card['confirm'] is None and card['question'] is None and card['note']
    assert confirm(alone.client, {**card, 'confirm': {'check': 'x'}}).json()['note'] == card['note'] and count('leave_requests') == 0


def test_a_task_expires_and_unknown_things_are_refused(person):
    member = person('Member', balance=5)
    card = begin(member.client, 'apply_leave')
    path = f"{URL}drafts/{card['id']}/"
    assert member.client.patch(path, {'key': 'salary', 'value': '1'}, content_type='application/json').status_code == 400
    assert member.client.post(URL + 'tasks/', {'task': 'delete_everyone'}, content_type='application/json').status_code == 403
    execute("UPDATE ai_drafts SET updated_at=now()-interval '31 minutes'")
    assert reply(member.client, card, 'reason', 'x')['status'] == 'expired'
    assert member.client.get(path + 'options/?key=kind').json() == []

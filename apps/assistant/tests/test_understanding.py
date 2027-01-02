"""What people say in their own words, follow-ups about an open card, and a network that fails."""
import socket
from datetime import date

import pytest
import requests
from urllib3.connection import HTTPSConnection

from apps.assistant.providers import connection
from apps.assistant.services.chat import NOT_ALL
from apps.assistant.tasks.leave import understand_leave
from apps.assistant.tests.conftest import ask, begin, only, reply
from apps.assistant.tests.test_tasks import book, scene, weekday  # noqa: F401
from apps.assistant.tools.words import said_day, said_time
from apps.hrms.services.leave_rules import FULL_DAY

TODAY = date(2027, 1, 2)  # A Saturday.


@pytest.mark.parametrize('said, day', [
    ('22 February 2027', '2027-02-22'), ('22nd of February, 2027', '2027-02-22'), ('Mon 22 Feb 2027', '2027-02-22'), ('February 22', '2027-02-22'),
    ('22/02/2027', '2027-02-22'), ('2027-02-22', '2027-02-22'), ('today', '2027-01-02'), ('Tomorrow', '2027-01-03'),
    ('day after tomorrow', '2027-01-04'), ('on Monday', '2027-01-04'), ('this friday', '2027-01-08'), ('30 December', '2027-12-30'),
    ('next Monday', 'next Monday'), ('31 February', '31 February'), ('soon', 'soon'), ('monkey', 'monkey'),
])
def test_days_as_people_say_them(said, day):
    assert said_day(said, TODAY) == day


def test_a_day_without_a_year_is_the_next_one():
    assert said_day('5 January', date(2026, 12, 20)) == '2027-01-05'


@pytest.mark.parametrize('said, time', [('3 pm', '15:00'), ('3:30 p.m.', '15:30'), ('12 am', '00:00'), ('12.15pm', '12:15'), ('15:00', '15:00'),
                                         ('3', '3'), ('13 pm', '13 pm')])
def test_times_as_people_say_them(said, time):
    assert said_time(said) == time


@pytest.mark.parametrize('said, understood', [
    ({'from_day': 'x', 'part': 'half day'}, {'from_day': 'x', 'to_day': 'x', 'part': 'half'}),
    ({'from_day': 'x', 'kind': 'Half-day leave'}, {'from_day': 'x', 'to_day': 'x', 'part': 'half'}),
    ({'part': 'in the morning'}, {'part': 'first_half'}), ({'part': '2nd half'}, {'part': 'second_half'}), ({'part': 'afternoon'}, {'part': 'second_half'}),
    ({'from_day': 'x', 'part': 'full day'}, {'from_day': 'x', 'part': FULL_DAY}), ({'kind': 'Leave'}, {'kind': 'Leave'}), ({'part': 'odd'}, {'part': 'odd'}),
])
def test_half_days_in_other_words(said, understood):
    assert understand_leave(said) == understood


@pytest.mark.django_db
def test_half_a_day_asks_which_half_and_is_never_a_whole_day(person):
    member, day = person('Member', balance=5), weekday(20)
    card = begin(member.client, 'apply_leave', from_day=f'{day.day} {day:%B %Y}', part='half-day', reason='Trip')
    assert card['question']['key'] == 'part' and [item['label'] for item in card['question']['options']] == ['First half', 'Second half']
    assert card['question']['more'] is False and card['note'] == ''
    known = {row['key']: row['value'] for row in reply(member.client, card, 'part', 'second_half')['filled']}
    assert known['part'] == 'Second half' and known['from_day'] == known['to_day']


@pytest.mark.django_db
def test_what_does_not_fit_is_asked_and_not_replaced(scene):  # noqa: F811
    card = book(scene, minutes='40')
    assert card['question']['key'] == 'minutes' and 'Nothing fits' in card['note']


@pytest.mark.django_db
def test_the_ai_knows_the_open_card_but_not_what_was_written_on_it(person, ai):
    member, day = person('Member', balance=5), weekday(20)
    ai.use('start_task', task='apply_leave', details={'from_day': str(day), 'to_day': str(day)})
    events = ask(member.client, 'Leave please')
    card, conversation = only(events, 'card')[0], only(events, 'start')[0]['conversation_id']
    ai.use('change_task', details={'part': 'half a day'})
    changed = only(ask(member.client, 'Apply. For a half a day leave.', conversation_id=conversation), 'card')[0]
    assert changed['id'] == card['id'] and changed['question']['key'] == 'part'
    assert 'Open on their screen now: the card apply_leave' in ai.seen[-1] and 'still asks for: Reason' in ai.seen[-1]
    changed = reply(member.client, changed, 'part', 'first_half')
    reply(member.client, changed, 'reason', 'A private matter')
    ai.say('Confirm it on the card.')
    ask(member.client, 'What now?', conversation_id=conversation)
    assert 'only have to confirm' in ai.seen[-1] and 'private matter' not in ai.everything_sent


@pytest.mark.django_db
def test_what_was_found_stays_when_the_ai_fails_after_it(person, ai):
    someone = person('Someone', balance=5)
    ai.use('leave_balance').fail('Slow')
    events = ask(someone.client, 'How much leave do I have?')
    assert only(events, 'card') and only(events, 'text') == [{'text': NOT_ALL}] and events[-1][0] == 'done'


@pytest.mark.django_db
def test_a_second_part_of_the_question_is_answered_too(person, ai):
    someone, day = person('Someone', balance=5, manager_id=person('Boss').employee_id), str(weekday(20))
    ai.use('start_task', task='apply_leave', details={'from_day': day, 'to_day': day, 'reason': 'Trip'}).say('Nobody is away.')
    events = ask(someone.client, 'Leave on that day, and tell me who is away')
    assert only(events, 'text') == [{'text': 'Nobody is away.'}]
    assert {'label': 'Left afterwards', 'value': '4 days'} in only(events, 'card')[0]['confirm']['rows']


@pytest.mark.django_db
def test_asking_again_after_a_failure_is_not_kept_twice(person, ai):
    someone = person('Someone')
    ai.fail('Slow')
    conversation = only(ask(someone.client, 'Who is my manager?'), 'start')[0]['conversation_id']
    ai.say('Nobody.')
    ask(someone.client, 'Who is my manager?', conversation_id=conversation)
    assert ai.seen[-1].count('Who is my manager?') == 1
    assert [message['role'] for message in someone.client.get('/api/v1/ai/conversation/').json()['messages']] == ['user', 'assistant']


@pytest.fixture
def network(monkeypatch):
    """Counts the tries to connect. The first ones stall, as on the network where this was found."""
    def make(stalls):
        tries = []

        def connect(self):
            tries.append(self.timeout)
            if len(tries) <= stalls:
                raise TimeoutError('handshake')
            self.sock = socket.socket()
        monkeypatch.setattr(HTTPSConnection, 'connect', connect)
        return tries
    return make


def test_a_connection_that_stalls_is_opened_again(network):
    tries = network(stalls=2)
    found = connection.PatientConnection('ai.example', timeout=20)
    found.connect()
    assert tries == list(connection.TRIES[:3]) and found.timeout == 20 and found.sock.gettimeout() == 20
    found.close()


def test_without_any_connection_it_stops_and_says_so(network):
    tries = network(stalls=99)
    with pytest.raises(requests.ConnectTimeout):
        connection.opened().get('https://ai.example/', timeout=20)
    assert tries == list(connection.TRIES)


def test_one_session_for_everybody_keeps_no_cookies():
    from http.cookiejar import Cookie
    session = connection.opened()
    cookie = Cookie(0, 'a', 'b', None, False, 'ai.example', True, False, '/', True, True, None, False, None, None, {})
    assert session.cookies.get_policy().set_ok(cookie, requests.cookies.MockRequest(requests.Request('GET', 'https://ai.example/').prepare())) is False

"""Nobody gets more from the assistant than from the pages. This is the most important file of the assistant."""
import json

import pytest

from apps.common import permissions as P
from apps.assistant.tests.conftest import URL, ask, begin, confirm, only, reply
from apps.assistant.tools import every, registry  # noqa: F401
from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.db.rls import rls_context
from apps.recruitment.tests.test_interviews import finish, schedule, send_feedback, to_schedule

pytestmark = pytest.mark.django_db

HIRING = {'find_candidates', 'candidate_details', 'show_private_details', 'pipeline', 'summarize'}
FOR_ALL = {'my_todo', 'leave_balance', 'leave_history', 'show_leave_request', 'who_is_away', 'leave_rules', 'plan_time_off',
           'leave_decision_facts', 'find_people', 'how_to', 'start_task', 'change_task'}


def use(someone, tool, /, **arguments):
    return registry.call(someone.actor, tool, arguments)


@pytest.mark.parametrize('permissions, more', [
    ((), set()),
    (('reviews.do',), HIRING),
    (('interviews.take',), HIRING | {'list_interviews'}),
    (('interviews.schedule',), HIRING | {'list_interviews'}),
    (('candidates.manage',), HIRING | {'list_interviews'}),
    (('jobs.manage',), {'list_jobs'}),
    (('leave.view', 'leave.manage', 'leave.requests', 'leave.approve'), set()),
])
def test_the_ai_is_only_offered_tools_of_this_person(person, ai, permissions, more):
    someone = person('Someone', *permissions)
    ask(someone.client, 'Hello')
    assert ai.tools[0] == FOR_ALL | more


def test_every_tool_is_refused_without_its_permission_even_when_the_ai_asks_for_it(person, submit):
    _, application = submit()
    nobody = person('Nobody')
    everything = {
        'find_candidates': {}, 'candidate_details': {'application_id': str(application['id'])}, 'pipeline': {}, 'list_jobs': {},
        'show_private_details': {'application_id': str(application['id']), 'what': 'contact'},
        'summarize': {'application_id': str(application['id']), 'kind': 'candidate'},
        'list_interviews': {'from_day': '2027-01-01', 'to_day': '2027-01-31'},
    }
    assert set(everything) == set(registry.TOOLS) - FOR_ALL  # A new tool has to be added here or above.
    for name, arguments in everything.items():
        outcome, result = use(nobody, name, **arguments)
        assert (outcome, result.data, result.cards, result.material) == ('refused', {'error': registry.REFUSED}, [], None), name
    assert {row['outcome'] for row in fetch_all('SELECT outcome FROM ai_tool_calls WHERE user_id=%s', (nobody.actor.id,))} == {'refused'}


@pytest.mark.parametrize('method, path', [
    ('get', 'status/'), ('post', 'chat/'), ('post', 'tasks/'), ('get', 'conversation/'), ('get', 'usage/'),
])
def test_without_ai_use_nothing_opens_and_strangers_are_signed_out(person, client, method, path):
    body = {'chat/': {'message': 'Hi'}, 'tasks/': {'task': 'apply_leave'}}.get(path)
    arguments = {'data': body, 'content_type': 'application/json'} if body else {}
    assert getattr(person('Without', use=False).client, method)(URL + path, **arguments).status_code == 403
    assert getattr(client, method)(URL + path, **arguments).status_code == 401


def test_a_missing_and_a_forbidden_candidate_look_the_same(person, submit):
    _, application = submit()
    reviewer = person('Reviewer', 'reviews.do')
    forbidden = use(reviewer, 'candidate_details', application_id=str(application['id']))
    missing = use(reviewer, 'candidate_details', application_id='00000000-0000-0000-0000-000000000001')
    assert forbidden[0] == missing[0] == 'refused' and forbidden[1].data == missing[1].data
    assert use(reviewer, 'find_candidates', name='Synthetic')[1].data['total'] == 0
    assert use(reviewer, 'pipeline')[1].data['jobs'] == []


def test_interviewers_only_reach_their_own_candidates(person, setup_interviews, admin, submit):
    data = setup_interviews
    schedule(admin, data)
    panel_user = data['panel'][0]
    execute("INSERT INTO user_permissions (user_id,permission_id,granted_by) SELECT %s,id,%s FROM permissions WHERE key IN ('ai.use','assistant.create')",
            (panel_user[0].id, panel_user[0].id))
    _, other = submit(full_name='Somebody Else', email='else@example.test')
    outcome, result = registry.call(panel_user[0], 'find_candidates', {})
    assert outcome == 'ok' and [row['name'] for row in result.data['candidates']] == ['Synthetic Applicant']
    assert registry.call(panel_user[0], 'candidate_details', {'application_id': str(other['id'])})[0] == 'refused'
    stranger = person('Other interviewer', 'interviews.take')
    period = {'from_day': '2026-01-01', 'to_day': '2026-03-01'}
    assert registry.call(stranger.actor, 'list_interviews', period)[1].data['interviews'] == []


def test_a_permission_that_is_taken_away_counts_at_once(person, submit):
    submit()
    hr = person('HR', 'candidates.manage')
    assert use(hr, 'find_candidates')[1].data['total'] == 1
    execute("DELETE FROM user_permissions WHERE user_id=%s AND permission_id IN (SELECT id FROM permissions WHERE key=ANY(%s))", (hr.actor.id, list(P.expand(['candidates.manage']))))
    assert use(hr, 'find_candidates')[0] == 'refused'  # hr.actor still says they have it.
    execute('UPDATE users SET is_active=false WHERE id=%s', (hr.actor.id,))
    assert use(hr, 'my_todo')[0] == 'refused'


def test_old_answers_go_when_a_permission_goes(person, ai):
    hr = person('HR', 'candidates.manage')
    ask(hr.client, 'Who applied?')
    assert len(hr.client.get(URL + 'conversation/').json()['messages']) == 2
    execute("DELETE FROM user_permissions WHERE user_id=%s AND permission_id IN (SELECT id FROM permissions WHERE key=ANY(%s))", (hr.actor.id, list(P.expand(['candidates.manage']))))
    assert hr.client.get(URL + 'conversation/').json() == {'id': None, 'messages': []}
    hr.client.get(URL + 'status/')
    assert fetch_one('SELECT COUNT(*) AS n FROM ai_messages')['n'] == 0


def test_private_details_are_on_the_card_and_never_sent(person, submit, ai):
    _, application = submit()
    execute("UPDATE applications SET step='screening_pending' WHERE id=%s", (application['id'],))
    hr = person('HR', 'candidates.manage', 'calls.log', 'pay.view', role='hr')
    call = {'request_id': '00000000-0000-4000-8000-000000000001', 'outcome': 'connected', 'recommendation': 'proceed',
            'current_pay': 654321, 'expected_pay': 987654, 'notes': 'Very private note'}
    response = hr.client.post(f"/api/v1/recruitment/applications/{application['id']}/calls/", call, content_type='application/json')
    assert response.status_code == 200, response.content
    for what in ('contact', 'pay', 'calls'):
        ai.use('show_private_details', application_id=application['id'], what=what).say('It is on the card.')
    seen, stored = [], ''
    for _ in range(3):
        seen.append(only(ask(hr.client, 'Show me'), 'card')[0]['rows'])
        stored += hr.client.get(URL + 'conversation/').content.decode()
    shown = json.dumps(seen, ensure_ascii=False)
    assert all(value in shown for value in ('applicant@example.test', '98765 00000', '₹654,321', '₹987,654', 'Very private note'))
    for private in ('applicant@example.test', '98765 00000', '654', '987', 'Very private note'):
        assert private not in ai.everything_sent
    # Neither is it kept in the history.
    assert 'Show me' in stored and 'Very private note' not in stored
    without = person('Other HR', 'candidates.manage')
    assert use(without, 'show_private_details', application_id=str(application['id']), what='pay')[0] == 'refused'
    assert use(without, 'show_private_details', application_id=str(application['id']), what='calls')[0] == 'refused'


def test_leave_of_others_needs_the_same_access_as_on_the_page(person, ai):
    boss = person('Boss Person')
    member = person('Team Member', manager_id=boss.employee_id, balance=10)
    stranger = person('Total Stranger', balance=10)
    card = begin(member.client, 'apply_leave', from_day='2027-02-01', to_day='2027-02-01', reason='Surgery of a relative', tell='nobody')
    request_id = confirm(member.client, card).json()['result']['href'].rsplit('/', 1)[-1]
    assert use(stranger, 'show_leave_request', request_id=request_id)[0] == 'refused'
    assert use(stranger, 'leave_history', whose='team')[1].data['requests'] == []
    assert use(stranger, 'leave_history', whose='everyone')[0] == 'refused'
    assert use(stranger, 'leave_balance', person='Team Member')[0] == 'refused'
    assert use(stranger, 'leave_decision_facts', request_id=request_id)[0] == 'refused'
    outcome, result = use(boss, 'show_leave_request', request_id=request_id)
    assert outcome == 'ok' and 'Surgery' in json.dumps(result.cards) and 'Surgery' not in registry.as_text(result.data)
    told = use(boss, 'leave_history', whose='team')[1].data
    assert told['totals'] == [{'person': 'Team Member', 'year': 2027, 'status': 'pending', 'working_days': '1'}]
    history = told['requests']
    assert [row['person'] for row in history] == ['Team Member'] and 'kind' not in history[0]
    balance = use(member, 'leave_balance')[1]
    assert balance.data['balances'][0]['days_left'] == '9' and balance.cards[0]['rows'][0]['value'] == '9 days left, 1 day waiting for approval'
    facts = use(boss, 'leave_decision_facts', request_id=request_id)[1].data
    assert facts['balance_now'] == '10' and 'Surgery' not in registry.as_text(facts)


def test_leave_opens_under_my_team_or_under_my_leave(person, ai):
    boss = person('Boss Person', balance=5)
    member = person('Team Member', manager_id=boss.employee_id, balance=10)
    hr = person('HR', 'leave.requests', role='hr')
    copied = person('Copied Colleague')
    card = begin(member.client, 'apply_leave', from_day='2027-02-01', to_day='2027-02-01', reason='Surgery', tell='nobody')
    mine = confirm(member.client, card).json()['result']['href']
    request_id = mine.rsplit('/', 1)[-1]
    team = f'/leave/approvals/{request_id}'
    assert mine == f'/leave/requests/{request_id}'
    execute('INSERT INTO leave_request_cc (leave_request_id, employee_id) VALUES (%s, %s)', (request_id, copied.employee_id))

    def opens(someone, tool, **arguments):
        result = use(someone, tool, **arguments)[1]
        card, = result.cards
        return [card['href']] if 'href' in card else [item['href'] for item in card['items']], [source['label'] for source in result.sources]
    for someone, whose, page, source in ((member, 'mine', mine, 'My leave'), (boss, 'team', team, 'My team'), (hr, 'everyone', team, 'My team')):
        assert opens(someone, 'leave_history', whose=whose) == ([page], [source])
    for someone, page in ((member, mine), (boss, team), (hr, team), (copied, mine)):
        assert opens(someone, 'show_leave_request', request_id=request_id)[0] == [page]
    # The boss has no work in hiring, so the overview of hiring is not offered.
    assert opens(boss, 'my_todo') == ([team], ['My team'])
    assert use(boss, 'leave_decision_facts', request_id=request_id)[1].sources[0]['href'] == team
    period = {'from_day': '2027-02-01', 'to_day': '2027-02-02'}
    assert [use(someone, 'who_is_away', **period)[1].sources[0]['label'] for someone in (member, boss, hr)] == ['My leave', 'My team', 'My team']
    card = begin(boss.client, 'decide_leave', request='Team Member', decision='approve')
    assert confirm(boss.client, card).json()['result']['href'] == team


def test_pages_of_people_are_only_offered_to_those_who_can_open_them(person):
    plain, lead = person('Plain Person'), person('Lead Person', 'departments.manage')
    for someone, can_open in ((plain, False), (lead, True)):
        assert bool(use(someone, 'find_people', text='Plain')[1].sources) is can_open
        assert ('/people/teams' in json.dumps(use(someone, 'how_to')[1].data)) is can_open


def test_somebody_elses_conversation_and_task_cannot_be_used(person, ai):
    two = person('Two')
    one = person('One', balance=5, manager_id=two.employee_id)
    card = begin(one.client, 'apply_leave', from_day='2027-02-01', to_day='2027-02-01', reason='Mine', tell='nobody')
    conversation = one.client.get(URL + 'conversation/').json()['id']
    assert two.client.get(URL + 'conversation/').json()['id'] is None
    assert only(ask(two.client, 'Go on', conversation_id=conversation), 'error')
    assert two.client.patch(f"{URL}drafts/{card['id']}/", {'key': 'reason', 'value': 'x'}, content_type='application/json').status_code == 404
    assert confirm(two.client, card).status_code == 404
    assert two.client.delete(f"{URL}drafts/{card['id']}/").status_code == 404
    assert two.client.get(f"{URL}drafts/{card['id']}/options/?key=kind").status_code == 404
    two.client.delete(URL + 'conversation/')
    assert one.client.get(URL + 'conversation/').json()['id'] == conversation


def test_usage_shows_numbers_only_and_only_to_people_who_manage_it(person, ai):
    ask(person('Asker').client, 'A very secret question')
    assert person('Employee').client.get(URL + 'usage/').status_code == 403
    response = person('Manager', 'ai.manage').client.get(URL + 'usage/')
    assert response.status_code == 200 and response.json()['days'][0]['questions'] == 1 and 'secret' not in response.content.decode()


def test_confidential_feedback_is_neither_shown_nor_sent(person, setup_interviews, admin, ai, settings):
    data = setup_interviews
    interview = schedule(admin, data)
    finish(interview)
    assert send_feedback(data, interview, confidential=True, note='Hidden remark').status_code == 201
    application_id = str(data['application']['id'])
    hr = person('HR', 'candidates.manage')
    card = only(ask(hr.client, summary={'kind': 'rounds', 'application_id': application_id}), 'card')[0]
    assert 'Round 1' not in json.dumps(card) and card['points'] == []
    trusted = person('Trusted', 'candidates.manage', 'feedback.confidential')
    card = only(ask(trusted.client, summary={'kind': 'rounds', 'application_id': application_id}), 'card')[0]
    assert any('confidential' in note for note in card['notes']) and ai.seen == []  # They may read it, but the provider may not.


def test_the_database_keeps_conversations_apart_too(person, ai):
    """As the restricted role of production, and with the actor of somebody else, super admins included."""
    from apps.common.tests.test_database_roles import SQL
    for name in ('roles.sql', 'grants.sql'):
        execute((SQL / name).read_text(encoding='utf-8'), None)
    boss = person('Super', 'ai.manage', role='super_admin')
    owner = person('Owner', balance=5, manager_id=boss.employee_id)
    execute('SET LOCAL ROLE pravi_app')
    ask(owner.client, 'Only mine')
    card = begin(owner.client, 'apply_leave', from_day='2027-02-01', to_day='2027-02-01', reason='Mine', tell='nobody')
    done = confirm(owner.client, card)
    assert done.status_code == 200 and done.json()['status'] == 'done', done.content
    for table, own in (('ai_conversations', 1), ('ai_messages', 1), ('ai_drafts', 1), ('ai_usage', 1), ('ai_tool_calls', 0)):
        with rls_context(owner.actor.id):
            assert fetch_one(f'SELECT COUNT(*) AS n FROM {table}')['n'] == own, table
        with rls_context(boss.actor.id):
            others = fetch_one(f'SELECT COUNT(*) AS n FROM {table}')['n']
            assert (others > 0) == (table in ('ai_usage', 'ai_tool_calls')), table
    assert owner.client.delete(URL + 'conversation/').status_code == 204
    with rls_context(owner.actor.id):
        assert fetch_one('SELECT COUNT(*) AS n FROM ai_conversations')['n'] == 0


def test_questions_are_stored_encrypted(person, ai):
    ask(person('Owner').client, 'Readable words')
    stored = fetch_one('SELECT title_enc,(SELECT string_agg(body_enc,\' \') FROM ai_messages) AS bodies FROM ai_conversations')
    assert 'Readable' not in stored['title_enc'] + stored['bodies']


def test_super_admins_leave_a_trace_when_they_open_somebody(person, submit):
    _, application = submit()
    boss = person('Super', 'candidates.manage', role='super_admin')
    use(boss, 'candidate_details', application_id=str(application['id']))
    assert fetch_one("SELECT COUNT(*) AS n FROM audit_events WHERE action='candidate.opened' AND actor_id=%s", (boss.actor.id,))['n'] == 1


def test_an_interviewer_option_is_only_somebody_with_the_permission(person, submit):
    _, application = submit()
    to_schedule(application)
    hr = person('HR', 'interviews.schedule', 'candidates.manage')
    allowed, other = person('Allowed Interviewer', 'interviews.take'), person('Not Allowed')
    card = reply(hr.client, begin(hr.client, 'schedule_interview'), 'candidate', str(application['id']))
    assert [item['label'] for item in card['question']['options']] == ['Allowed Interviewer']
    assert reply(hr.client, card, 'interviewers', [str(other.employee_id)])['question']['key'] == 'interviewers'
    assert reply(hr.client, card, 'interviewers', [str(allowed.employee_id)])['question']['key'] == 'day'
    assert person('Plain').client.post(URL + 'tasks/', {'task': 'schedule_interview'}, content_type='application/json').status_code == 403

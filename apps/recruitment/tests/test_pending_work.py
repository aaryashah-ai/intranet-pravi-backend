"""Home page counts, platforms to post, and the log of candidates a super admin opens."""
import json
from uuid import uuid4

import pytest
from django.core.management import call_command

from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.recruitment.api import routes
from .test_interviews import finish, post, schedule, send_feedback, setup_interviews  # noqa: F401
from .test_reviews import reviewers  # noqa: F401
from .test_screening_workflow import hr, shortlisted  # noqa: F401

pytestmark = pytest.mark.django_db
BASE = '/api/v1/recruitment/'
HOME = '/api/v1/pending-work/'


def home(client):
    response = client.get(HOME)
    assert response.status_code == 200, response.content
    return response.json()


def opened():
    return [(row['actor_id'], row['entity_id'], json.loads(row['new_value'])['view']) for row in fetch_all(
        "SELECT * FROM audit_events WHERE action='candidate.opened' ORDER BY chain_seq")]


def test_home_needs_sign_in_and_hides_work_a_person_cannot_do(client, staff):
    assert client.get(HOME).status_code == 401
    names = {'reviews', 'calls', 'callbacks', 'feedback', 'feedback_skips', 'channels_to_post'}
    assert home(staff(role='employee', permissions=())[1]) == dict.fromkeys(names)
    shown = {role: {name for name, value in home(staff(role=role)[1]).items() if value is not None}
             for role in ('hr', 'admin', 'super_admin')}
    assert shown == {'hr': {'calls', 'callbacks', 'channels_to_post'}, 'admin': {'channels_to_post'},
                     'super_admin': {'reviews', 'feedback', 'feedback_skips', 'channels_to_post'}}
    assert home(staff(role='hr', permissions={'calls.log'})[1])['calls'] is None


def test_review_count_is_personal(reviewers, submit):  # noqa: F811
    submit()
    main, helper = reviewers
    assert home(main[1])['reviews'] == main[1].get(BASE + 'reviews/mine/').json()['total'] == 1
    assert home(helper[1])['reviews'] == 0


def test_call_and_callback_counts(shortlisted, hr):  # noqa: F811
    def pending():
        counts = home(hr[1])
        return counts['calls'], counts['callbacks']
    path = f"applications/{shortlisted['id']}/calls/"
    assert pending() == (1, 0)
    assert post(hr[1], path, {'outcome': 'no_answer'}).status_code == 200
    assert pending() == (1, 0)
    assert post(hr[1], path, {'outcome': 'call_back', 'callback_at': '2099-01-01T10:00:00+05:30'}).status_code == 200
    assert pending() == (0, 0)  # Agreed for a later day.
    execute("UPDATE screening_calls SET callback_at=now() WHERE outcome='call_back'")
    assert pending() == (0, 1)
    assert hr[1].get(BASE + 'screening-callbacks/').json()['total'] == 1
    assert post(hr[1], path, {'outcome': 'no_answer'}).status_code == 200
    assert pending() == (1, 0)
    execute('UPDATE settings SET screening_call=false')
    assert pending() == (0, 0)


def test_feedback_and_skip_counts(setup_interviews, admin):  # noqa: F811
    first, second = (person[1] for person in setup_interviews['panel'])
    interview = schedule(admin, setup_interviews)
    assert home(first)['feedback'] == 0
    finish(interview)
    assert home(first)['feedback'] == home(second)['feedback'] == 1
    assert home(admin[1])['feedback_skips'] == 0
    assert post(first, f"interviews/{interview['id']}/skips/", {'reason': 'Synthetic'}).status_code == 201
    assert home(admin[1])['feedback_skips'] == len(admin[1].get(BASE + 'feedback-skips/pending/').json()) == 1
    assert home(first)['feedback'] == 1  # Still missing until the skip is approved.
    assert send_feedback(setup_interviews, interview).status_code == 201
    assert home(first)['feedback'] == home(second)['feedback'] == home(admin[1])['feedback_skips'] == 0


def test_platforms_to_post(make_job, staff, department):
    client = staff(role='hr')[1]
    url = BASE + 'channels/to-post/'
    job = make_job()
    make_job(status='draft', live=False)
    listed = client.get(url).json()
    assert listed['total'] == home(client)['channels_to_post'] == 2
    assert [(row['job_id'], row['job_title'], row['platform']) for row in listed['items']] == [
        (job['id'], 'Engineer', 'indeed'), (job['id'], 'Engineer', 'linkedin')]
    channels = {row['platform']: row for row in client.get(f"{BASE}jobs/{job['id']}/channels/").json()}
    assert listed['items'][0]['application_path'] == channels['indeed']['application_path']
    assert client.get(url, {'limit': 1, 'offset': 1}).json()['items'][0]['platform'] == 'linkedin'
    response = client.patch(f"{BASE}jobs/{job['id']}/channels/linkedin/", {
        'status': 'live', 'posting_url': 'https://linkedin.example.test/1'}, content_type='application/json')
    assert response.status_code == 200
    assert home(client)['channels_to_post'] == 1
    execute('UPDATE departments SET is_active=false WHERE id=%s', (department,))
    assert home(client)['channels_to_post'] == client.get(url).json()['total'] == 0
    assert staff(role='employee', permissions=())[1].get(url).status_code == 403


def test_super_admin_candidate_views_are_logged(shortlisted, admin, hr, staff):  # noqa: F811
    application = str(shortlisted['id'])
    resume = fetch_one('SELECT id FROM resumes')['id']
    paths = [f'applications/{application}/', f'resumes/{resume}/content/', f'applications/{application}/calls/']
    for path in paths:
        assert admin[1].get(BASE + path).status_code == 200
        assert hr[1].get(BASE + path).status_code == 200
    views = [(admin[0].id, application, view) for view in ('profile', 'resume', 'calls')]
    assert opened() == views
    # Lists, missing records and refused requests are not views.
    assert admin[1].get(BASE + 'applications/').status_code == 200
    assert admin[1].get(f'{BASE}applications/{uuid4()}/').status_code == 404
    assert staff(role='super_admin', permissions=())[1].get(BASE + paths[0]).status_code == 403
    assert opened() == views
    stored = json.dumps(fetch_all("SELECT new_value FROM audit_events WHERE action='candidate.opened'"))
    assert 'Synthetic' not in stored and 'example.test' not in stored
    call_command('verify_audit_chain')


def test_feedback_view_is_logged(setup_interviews, admin):  # noqa: F811
    interview = schedule(admin, setup_interviews)
    finish(interview)
    path = f"{BASE}interviews/{interview['id']}/feedback/"
    assert admin[1].get(path).status_code == 404
    assert send_feedback(setup_interviews, interview).status_code == 201
    assert setup_interviews['panel'][0][1].get(path).status_code == 200
    assert opened() == []
    assert admin[1].get(path).status_code == 200
    assert opened() == [(admin[0].id, str(setup_interviews['application']['id']), 'feedback')]


def test_record_is_not_shown_when_the_view_cannot_be_logged(submit, admin, monkeypatch):
    _, application = submit()

    def fail(*args):
        raise RuntimeError('Synthetic audit outage')
    monkeypatch.setattr(routes, 'record_open', fail)
    with pytest.raises(RuntimeError, match='audit outage'):
        admin[1].get(f"{BASE}applications/{application['id']}/")


def test_round_settings_keep_the_old_values(setup_interviews, admin):  # noqa: F811
    old = setup_interviews['config']
    new = {'rounds': [{'name': 'Practical', 'questions': []}], 'reminder_time': '10:30'}
    assert admin[1].put(BASE + 'settings/interviews/', new, content_type='application/json').status_code == 200
    event = fetch_one("SELECT * FROM audit_events WHERE action='interviews.workflow_configured' ORDER BY chain_seq DESC LIMIT 1")
    before, after = json.loads(event['old_value']), json.loads(event['new_value'])
    assert [row['name'] for row in before['rounds']] == ['Technical', 'Culture'] and before['reminder_time'] == '09:00:00'
    assert before['rounds'][0]['questions'] == old['rounds'][0]['questions']
    assert after == {'rounds': [{'position': 1, 'name': 'Practical', 'questions': []}], 'reminder_time': '10:30:00'}

    question = {'id': str(uuid4()), 'label': 'Teamwork', 'kind': 'written'}
    response = admin[1].put(BASE + 'interview-rounds/1/questions/', {'questions': [question]}, content_type='application/json')
    assert response.status_code == 200, response.content
    event = fetch_one("SELECT * FROM audit_events WHERE action='interviews.questions_updated'")
    assert json.loads(event['old_value']) == {'round': 1, 'questions': []}
    assert json.loads(event['new_value']) == {'round': 1, 'questions': [question]}
    call_command('verify_audit_chain')

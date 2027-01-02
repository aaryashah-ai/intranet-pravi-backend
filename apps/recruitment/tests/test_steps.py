"""The whole path of a candidate, and proof that nothing outside the plan is possible."""
import json
from datetime import timedelta
from uuid import uuid4

import pytest
from django.db import connection
from django.utils import timezone

from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.recruitment.steps import BY_HAND, CLOSED, INTERVIEW, NEXT, STEPS
from .test_interviews import (  # noqa: F401
    booking, confirm, feedback, finish, make_panel, next_round, post, schedule, send_feedback, setup_interviews, step,
)
from .test_approvals import answer, ask
from .test_reviews import make_reviewer, move, pending, reviewers, send  # noqa: F401
from .test_screening_workflow import hr  # noqa: F401

pytestmark = pytest.mark.django_db
BASE = '/api/v1/recruitment/'
BY_HAND_TARGETS = ('screening_pending', 'schedule_pending', 'call_pending', 'on_hold', 'rejected', 'withdrawn')
STORED = [name for name in STEPS if name != 'conducted']


def put_at(application, name, round=1, left='applied'):
    execute('UPDATE applications SET step=%s,round=%s,left_step=%s,joined_at=NULL WHERE id=%s',
            (name, round if name in INTERVIEW or name == 'on_hold' else None, left if name in CLOSED else None, application['id']))


def test_the_database_and_the_code_list_the_same_steps():
    check = fetch_one("SELECT pg_get_constraintdef(oid) AS text FROM pg_constraint WHERE conname='applications_step_check'")['text']
    assert {name for name in STEPS if f"'{name}'" in check} == set(STORED)
    assert set(NEXT) == set(STORED) and set(BY_HAND) <= set(NEXT)
    assert all(targets <= set(STORED) for targets in NEXT.values())
    assert all(targets <= NEXT[name] for name, targets in BY_HAND.items())


def test_every_move_by_hand_is_either_in_the_plan_or_refused(submit, admin):
    _, application = submit()
    for name in STORED:
        for target in BY_HAND_TARGETS:
            put_at(application, name)
            response = move(admin[1], application, name, target)
            allowed = target in BY_HAND.get(name, ())
            assert response.status_code == (200 if allowed else 409), (name, target, response.content)
            assert step(application) == (target if allowed else name)
            assert response.status_code == 409 or fetch_one('SELECT from_stage,to_stage FROM stage_events ORDER BY id DESC LIMIT 1') == {
                'from_stage': name, 'to_stage': target}


def test_actions_are_refused_at_every_other_step(submit, admin, hr, setup_interviews):  # noqa: F811
    application = setup_interviews['application']
    path = f"applications/{application['id']}/"
    actions = {
        'offer-calls/': ({'outcome': 'no_answer'}, admin, {'call_pending'}),
        'offer-email/': ({'subject': 'Offer', 'body': 'Hello'}, admin, {'called', 'offer_sent'}),
        'offer-answer/': ({'answer': 'rejected'}, admin, {'offer_sent'}),
        'joining/': ({'result': 'did_not_join'}, admin, {'accepted'}),
        'calls/': ({'outcome': 'no_answer'}, hr, {'screening_pending'}),
        'interviews/': (booking(setup_interviews), admin, {'schedule_pending'}),
        'approval/': ({'decision': 'approved'}, admin, set()),
    }
    for url, (body, person, steps) in actions.items():
        for name in STORED:
            if name in steps:
                continue
            put_at(application, name)
            assert post(person[1], path + url, body).status_code == 409, (url, name)
            assert step(application) == name
    for name in STORED:
        put_at(application, name)
        response = post(admin[1], 'reviews/assign-selected/', {'shares': [
            {'reviewer_id': str(make_reviewer_once(name)), 'application_ids': [str(application['id'])]}]})
        assert response.status_code == (200 if name in ('applied', 'shortlist_pending') else 409), name


def make_reviewer_once(name):
    return fetch_one("""SELECT e.id FROM employees e JOIN user_permissions up ON up.user_id=e.user_id
        JOIN permissions p ON p.id=up.permission_id WHERE p.key='reviews.do' LIMIT 1""")['id']


def test_one_resume_walks_through_every_stage(submit, admin, hr, manager, staff, setup_interviews):  # noqa: F811
    data = setup_interviews
    job, application = submit(data['job'], email='walker@example.test')
    data = {**data, 'application': application}
    path = f"applications/{application['id']}/"
    client = hr[1]

    def shown():
        row = client.get(BASE + path).json()
        return row['step'], row['round']
    assert shown() == ('applied', None)
    send(client, manager, application)
    assert shown() == ('shortlist_pending', None)
    review = manager[1].get(BASE + 'reviews/mine/').json()['items'][0]
    assert post(manager[1], f"reviews/{review['id']}/decision/", {'decision': 'shortlist'}).status_code == 200
    assert shown() == ('screening_pending', None)  # Nobody has to move a shortlisted person on.
    assert post(client, path + 'calls/', {'outcome': 'connected', 'recommendation': 'proceed'}).status_code == 200
    assert shown() == ('screened', None)
    assert move(client, application, 'screened', 'schedule_pending').status_code == 409  # Nobody approved it yet.
    assert ask(client, manager, application).status_code == 200
    assert shown() == ('approval_pending', None)
    assert answer(manager[1], application).json() == {'step': 'schedule_pending'}
    assert shown() == ('schedule_pending', 1)
    # HR books, as long as they have the permission their role comes with.
    without = staff(role='hr', permissions={'candidates.manage'})[1]
    assert post(without, path + 'interviews/', booking(data)).status_code == 403
    for round in (1, 2, 3):
        interview = schedule(hr, data, round=round) if round > 1 else schedule(hr, data)
        assert shown() == ('scheduled', round)
        finish(interview)
        assert shown() == ('conducted', round)
        # Round 3 has no form of its own, so it uses the last one that was set up.
        assert interview['round_name'] == ('Technical', 'Culture', 'Round 3')[round - 1]
        assert confirm(data, interview).status_code == 200
        assert shown() == ('feedback_pending', round)
        assert send_feedback(data, interview, answers=feedback(data)['answers'] if round == 1 else []).status_code == 201
        assert shown() == ('feedback_submitted', round)
        assert client.get(BASE + f"interviews/{interview['id']}/feedback/").status_code == 200
        execute("UPDATE interviews SET starts_at=starts_at-interval '30 days',ends_at=ends_at-interval '30 days'")
    assert move(client, application, 'feedback_submitted', 'on_hold', round=3).status_code == 200
    assert shown() == ('on_hold', 3)
    assert move(client, application, 'on_hold', 'call_pending').status_code == 200
    assert post(client, path + 'offer-calls/', {'outcome': 'no_answer'}).json() == {'step': 'call_pending'}
    assert post(client, path + 'offer-calls/', {'outcome': 'communicated'}).json() == {'step': 'called'}
    sent = post(client, path + 'offer-email/', {'subject': 'Offer: {{job_title}}', 'body': 'Dear {{candidate_name}}'})
    assert sent.status_code == 202, sent.content
    assert (sent.json()['subject'], sent.json()['body']) == ('Offer: Engineer', 'Dear Synthetic Applicant')
    assert shown() == ('offer_sent', 3)
    joining = (timezone.localdate() + timedelta(days=20)).isoformat()
    assert post(client, path + 'offer-answer/', {'answer': 'accepted', 'joining_on': joining}).json() == {'step': 'accepted'}
    row = client.get(BASE + path).json()
    assert (row['joining_on'], row['joined_at'], row['offer_email'], row['offer_call']) == (joining, None, 'queued', 'communicated')
    assert [call['outcome'] for call in client.get(BASE + path + 'offer-calls/').json()] == ['communicated', 'no_answer']
    history = client.get(BASE + path + 'history/').json()['stages']
    assert [row['to_stage'] for row in history if row['round'] in (None, 1)][:10] == [
        'applied', 'shortlist_pending', 'shortlisted', 'screening_pending', 'screened', 'approval_pending', 'schedule_pending',
        'scheduled', 'feedback_pending', 'feedback_submitted']


def test_interview_that_did_not_happen_is_booked_again(setup_interviews, admin, staff):  # noqa: F811
    data = setup_interviews
    interview = schedule(admin, data)
    assert confirm(data, interview, took_place=False).status_code == 409  # It has not ended yet.
    finish(interview)
    without = staff(role='hr', permissions={'candidates.manage'})[1]
    assert post(without, f"interviews/{interview['id']}/confirm/", {'took_place': True}).status_code == 403
    response = confirm(data, interview, took_place=False, reason='Candidate did not come')
    assert response.status_code == 200, response.content
    assert (response.json()['status'], response.json()['took_place']) == ('cancelled', False)
    assert [row['action'] for row in response.json()['history']] == ['scheduled', 'not_held']
    assert fetch_one('SELECT step,round FROM applications') == {'step': 'schedule_pending', 'round': 1}
    assert schedule(admin, data)['round'] == 1


def test_cancelled_interview_returns_to_scheduling_and_confirmed_one_stays(setup_interviews, admin):  # noqa: F811
    data = setup_interviews
    interview = schedule(admin, data)
    cancel = {'reason': 'Clash', 'expected_revision': 1}
    assert post(admin[1], f"interviews/{interview['id']}/cancel/", cancel).status_code == 200
    assert step(data['application']) == 'schedule_pending'
    interview = schedule(admin, data)
    finish(interview)
    assert confirm(data, interview).status_code == 200
    assert post(admin[1], f"interviews/{interview['id']}/cancel/", cancel).status_code == 409
    assert step(data['application']) == 'feedback_pending'


def test_excused_feedback_moves_on_by_itself(setup_interviews, admin):  # noqa: F811
    data = setup_interviews
    interview = schedule(admin, data)
    finish(interview)
    assert confirm(data, interview).status_code == 200
    assert post(admin[1], f"interviews/{interview['id']}/excuse/", {'reason': 'On leave'}).status_code == 200
    assert step(data['application']) == 'feedback_submitted'


def test_at_most_six_rounds(setup_interviews, admin):  # noqa: F811
    execute("UPDATE applications SET step='feedback_submitted',round=6")
    assert next_round(admin, setup_interviews).status_code == 409
    execute('UPDATE applications SET round=5')
    assert next_round(admin, setup_interviews).status_code == 200
    assert fetch_one('SELECT step,round FROM applications') == {'step': 'schedule_pending', 'round': 6}


def test_on_hold_goes_back_to_the_next_round(setup_interviews, admin):  # noqa: F811
    application = setup_interviews['application']
    execute("UPDATE applications SET step='on_hold',round=2")
    assert move(admin[1], application, 'on_hold', 'schedule_pending').status_code == 200
    assert fetch_one('SELECT step,round FROM applications') == {'step': 'schedule_pending', 'round': 3}
    # Older records may be on hold before their interview was finished: they return to that interview.
    execute("UPDATE applications SET step='schedule_pending',round=1")
    schedule(admin, setup_interviews)
    execute("UPDATE applications SET step='on_hold'")
    assert move(admin[1], application, 'on_hold', 'schedule_pending').status_code == 200
    assert fetch_one('SELECT step,round FROM applications') == {'step': 'scheduled', 'round': 1}


def test_agreement_answers(setup_interviews, admin):  # noqa: F811
    data = setup_interviews
    data['question']['kind'] = 'agreement'
    data['config']['rounds'][0]['questions'] = [data['question']]
    response = admin[1].put(BASE + 'settings/interviews/', data['config'], content_type='application/json')
    assert response.status_code == 200, response.content
    interview = schedule(admin, data)
    finish(interview)
    question = data['question']['id']
    assert send_feedback(data, interview, answers=[{'question_id': question, 'value': 'Maybe'}]).status_code == 400
    assert send_feedback(data, interview, answers=[{'question_id': question, 'value': 'Strongly Agree'}]).status_code == 201


# ---------- moving many, and two people at once ----------
def test_bulk_moves_are_all_or_nothing(submit, admin, staff):
    job, first = submit()
    _, second = submit(job, email='second@example.test')
    body = {'application_ids': [str(first['id']), str(second['id'])], 'from_step': 'applied', 'to': 'rejected'}
    put_at(second, 'screened')
    assert post(admin[1], 'moves/', body).status_code == 409
    assert (step(first), step(second)) == ('applied', 'screened')
    put_at(second, 'applied')
    request = {'request_id': str(uuid4()), **body}
    assert post(admin[1], 'moves/', request).json() == {'moved': 2}
    assert post(admin[1], 'moves/', request).json() == {'moved': 2}  # A retry does nothing twice.
    assert fetch_one("SELECT COUNT(*) AS n FROM stage_events WHERE to_stage='rejected'")['n'] == 2
    assert post(admin[1], 'moves/', body).status_code == 409
    assert post(admin[1], 'moves/', {**body, 'application_ids': [str(first['id'])] * 2}).status_code == 400
    assert post(admin[1], 'moves/', {**body, 'application_ids': []}).status_code == 422
    assert post(staff(role='employee', permissions={'reviews.do'})[1], 'moves/', body).status_code == 403


def test_an_old_page_cannot_decide_about_a_newer_round(setup_interviews, admin):  # noqa: F811
    application = setup_interviews['application']
    execute("UPDATE applications SET step='feedback_submitted',round=2")
    assert move(admin[1], application, 'feedback_submitted', 'rejected', round=1).status_code == 409
    assert move(admin[1], application, 'feedback_submitted', 'rejected', round=2).status_code == 200


# ---------- not selected, and back ----------
@pytest.mark.parametrize('left', ['applied', 'screening_pending', 'screened', 'feedback_submitted', 'on_hold'])
def test_bring_back_returns_to_the_step_they_left(setup_interviews, admin, left):  # noqa: F811
    application = setup_interviews['application']
    put_at(application, left, round=2)
    before = fetch_one('SELECT round FROM applications')['round']
    assert move(admin[1], application, left, 'rejected', reason='Not now').status_code == 200
    assert admin[1].get(BASE + f"applications/{application['id']}/").json()['left_step'] == left
    assert move(admin[1], application, 'rejected', 'back').status_code == 200
    assert fetch_one('SELECT step,round,left_step FROM applications') == {'step': left, 'round': before, 'left_step': None}
    assert move(admin[1], application, left, 'back').status_code == 409


def test_bring_back_after_a_manager_declined_asks_the_manager_again(reviewers, pending, admin):  # noqa: F811
    _, application = pending
    main = reviewers[0]
    review = fetch_one('SELECT id FROM reviews')['id']
    assert post(main[1], f'reviews/{review}/decision/', {'decision': 'not_shortlist'}).status_code == 200
    assert move(admin[1], application, 'rejected', 'back').status_code == 200
    assert step(application) == 'shortlist_pending'
    assert main[1].get(BASE + 'reviews/mine/').json()['total'] == 1
    # When that manager can no longer review, HR chooses somebody else.
    review = fetch_one("SELECT id FROM reviews WHERE status='pending'")['id']
    assert post(main[1], f'reviews/{review}/decision/', {'decision': 'not_shortlist'}).status_code == 200
    execute('DELETE FROM user_permissions WHERE user_id=%s', (main[0].id,))
    assert move(admin[1], application, 'rejected', 'back').status_code == 200
    assert step(application) == 'applied'


# ---------- offers ----------
def test_a_no_ends_the_offer_at_any_point(submit, admin):
    _, application = submit()
    path = f"applications/{application['id']}/"
    for name, url, body in (('call_pending', 'offer-calls/', {'outcome': 'declined', 'reason': 'Other offer'}),
                            ('called', 'offer-calls/', {'outcome': 'declined'}),
                            ('offer_sent', 'offer-answer/', {'answer': 'rejected'})):
        put_at(application, name)
        assert post(admin[1], path + url, body).json() == {'step': 'offer_rejected'}
        assert move(admin[1], application, 'offer_rejected', 'back').status_code == 409
    put_at(application, 'called')
    assert post(admin[1], path + 'offer-calls/', {'outcome': 'no_answer'}).status_code == 409


def test_offer_email_template_resend_and_refusals(submit, admin, staff):
    _, application = submit()
    path = f"applications/{application['id']}/offer-email/"
    created = admin[1].post(BASE + 'email-templates/', {'key': 'offer', 'name': 'Offer', 'subject': 'Offer', 'body': 'Hello'},
                            content_type='application/json')
    assert created.status_code == 201, created.content
    rejection = admin[1].post(BASE + 'email-templates/', {'key': 'candidate_rejection', 'name': 'No', 'subject': 'No', 'body': 'Sorry'},
                              content_type='application/json').json()['id']
    text = {'subject': 'Offer', 'body': 'Hello {{candidate_name}}', 'template_id': created.json()['id']}
    put_at(application, 'called')
    assert post(admin[1], path, {**text, 'template_id': rejection}).status_code == 400
    assert post(admin[1], path, {**text, 'body': '{{salary}}'}).status_code == 400
    assert post(staff(role='employee', permissions={'interviews.schedule'})[1], path, text).status_code == 403
    assert step(application) == 'called'
    assert post(admin[1], path, text).status_code == 202
    assert step(application) == 'offer_sent'
    assert post(admin[1], path, text).status_code == 409  # It is on its way.
    execute("UPDATE email_outbox SET status='failed'")
    assert post(admin[1], path, text).status_code == 202
    assert fetch_one("SELECT COUNT(*) AS n FROM email_outbox WHERE dedupe_key LIKE 'offer:%%'")['n'] == 2
    sender = fetch_one('SELECT email FROM users WHERE id=%s', (admin[0].id,))['email']
    assert {row['reply_to'] for row in fetch_all('SELECT reply_to FROM email_outbox')} == {sender}
    assert admin[1].get(BASE + f"applications/{application['id']}/emails/").json()['total'] == 2
    # A rejection email never uses the offer text.
    put_at(application, 'rejected')
    execute("INSERT INTO stage_events (application_id,to_stage) VALUES (%s,'rejected')", (application['id'],))
    refused = post(admin[1], f"applications/{application['id']}/rejection-email/", {'template_id': created.json()['id']})
    assert refused.status_code == 400


def test_joining(submit, admin):
    _, application = submit()
    path = f"applications/{application['id']}/joining/"
    day = timezone.localdate()
    put_at(application, 'accepted')
    assert post(admin[1], path, {'result': 'date'}).status_code == 400
    assert post(admin[1], path, {'result': 'date', 'joining_on': (day + timedelta(days=9)).isoformat()}).status_code == 200
    assert post(admin[1], path, {'result': 'joined'}).status_code == 400  # The date is still ahead.
    assert post(admin[1], path, {'result': 'joined', 'joining_on': (day - timedelta(days=1)).isoformat()}).json() == {'step': 'accepted'}
    assert fetch_one('SELECT joined_at FROM applications')['joined_at'] is not None
    assert post(admin[1], path, {'result': 'did_not_join'}).status_code == 409
    put_at(application, 'accepted')
    assert post(admin[1], path, {'result': 'did_not_join', 'reason': 'Changed their mind'}).json() == {'step': 'did_not_join'}


# ---------- who sees what ----------
def test_an_employee_account_for_someone_who_joined(submit, admin, staff, settings):
    settings.GOOGLE_ALLOWED_DOMAINS = ('example.test',)
    _, application = submit()
    employee = {'job_title': 'Analyst', 'joined_on': '2026-01-05', 'date_of_birth': '1995-05-12', 'blood_group': 'O+',
                'emergency_contact_name': 'Kin', 'emergency_contact_relation': 'Mother', 'emergency_contact_phone': '+91 98765 43210'}

    def create(person=admin, name='new', **changes):
        body = {'email': f'{name}@example.test', 'name': 'New Person', 'role': 'employee', 'employee': employee,
                'application_id': str(application['id']), **changes}
        return person[1].post('/api/v1/people/users/', data=json.dumps(body), content_type='application/json')

    def linked():
        return admin[1].get(f"{BASE}applications/{application['id']}/").json()['has_employee']
    put_at(application, 'accepted')
    assert create().status_code == 409  # They have not joined yet.
    execute('UPDATE applications SET joined_at=now() WHERE id=%s', (application['id'],))
    assert create(staff(role='admin', permissions={'people.manage'})).status_code == 403
    assert create(employee=None).status_code == 400
    person = staff(role='hr')  # HR makes employees and HR, never admins.
    for role in ('admin', 'super_admin'):
        assert create(person, role=role).status_code == 403
    assert create(application_id=str(uuid4())).status_code == 404
    assert not linked() and fetch_one('SELECT COUNT(*) AS n FROM employees WHERE application_id IS NOT NULL')['n'] == 0
    assert create(person).status_code == 201 and linked()
    assert fetch_one("SELECT e.application_id FROM employees e JOIN users u ON u.id=e.user_id WHERE u.email='new@example.test'") == {
        'application_id': application['id']}
    assert create(name='second').status_code == 409
    assert not fetch_all("SELECT id FROM users WHERE email='second@example.test'")


def test_a_permitted_scheduler_sees_only_candidates_at_interviews(submit, staff):
    _, application = submit()
    _, client = staff(role='employee', permissions={'interviews.schedule'})
    for name in STORED:
        put_at(application, name)
        assert client.get(BASE + 'applications/').json()['total'] == (1 if name in INTERVIEW else 0), name


def test_holders_name_whoever_has_the_candidate(submit, admin, staff, manager, setup_interviews):  # noqa: F811
    data = setup_interviews
    lead, lead_client = staff(role='hr')
    job, application = submit(data['job'], email='holder@example.test')
    data = {**data, 'application': application}
    path = f"applications/{application['id']}/"

    def holders():
        return lead_client.get(BASE + path).json()['holder_ids']
    assert holders() == []  # Nobody is in charge of the job, so all of HR is.
    execute('UPDATE jobs SET hr_owner_id=%s WHERE id=%s', (lead.id, job['id']))
    assert holders() == [str(lead.id)]
    send(lead_client, manager, application)
    assert holders() == [str(manager[2])]
    review = manager[1].get(BASE + 'reviews/mine/').json()['items'][0]
    assert post(manager[1], f"reviews/{review['id']}/decision/", {'decision': 'shortlist'}).status_code == 200
    assert holders() == [str(lead.id)]
    put_at(application, 'screened')
    assert ask(lead_client, manager, application).status_code == 200
    assert holders() == [str(manager[2])]
    assert answer(manager[1], application).status_code == 200
    assert holders() == [str(lead.id)]
    interview = schedule((lead, lead_client), data)
    panel = sorted(interview['panel_ids'])
    assert panel and sorted(holders()) == panel
    finish(interview)
    assert sorted(holders()) == panel
    put_at(application, 'rejected')
    assert holders() == [str(lead.id)]
    execute('UPDATE users SET is_active=FALSE WHERE id=%s', (lead.id,))
    assert admin[1].get(BASE + path).json()['holder_ids'] == []


def test_filter_uses_the_shown_step(setup_interviews, admin):  # noqa: F811
    interview = schedule(admin, setup_interviews)

    def total(name):
        return admin[1].get(BASE + 'applications/', {'step': name}).json()['total']
    assert (total('scheduled'), total('conducted')) == (1, 0)
    finish(interview)
    assert (total('scheduled'), total('conducted')) == (0, 1)

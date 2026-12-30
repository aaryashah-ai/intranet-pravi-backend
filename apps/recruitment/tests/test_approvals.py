"""One person approves a candidate before the first interview can be booked."""
from datetime import timedelta
from uuid import uuid4

import pytest
from django.db import connection
from django.utils import timezone

from apps.common.db.queries import execute, fetch_all, fetch_one
from .test_interviews import booking, make_panel, post, schedule, setup_interviews, step  # noqa: F401
from .test_reviews import make_reviewer, move, pending, reviewers  # noqa: F401
from .test_screening_workflow import hr, shortlisted  # noqa: F401

pytestmark = pytest.mark.django_db
BASE = '/api/v1/recruitment/'


def ask(client, person, *applications, **values):
    return post(client, 'approvals/request/', {
        'application_ids': [str(row['id']) for row in applications], 'approver_id': str(person[2]), **values})


def answer(client, application, decision='approved', **values):
    return post(client, f"applications/{application['id']}/approval/", {'decision': decision, **values})


def lines(client):
    return [(row['kind'], row['count']) for row in client.get(BASE + 'todo/').json() if row['kind'] == 'approval']


def shown(client, application):
    row = client.get(BASE + f"applications/{application['id']}/").json()
    return row['step'], row['round'], row['approver_id'], row['approval'], row['approval_reason']


@pytest.fixture
def screened(submit):
    _, application = submit()
    execute("UPDATE applications SET step='screened' WHERE id=%s", (application['id'],))
    return application


def test_yes_sends_the_candidate_to_be_scheduled(screened, hr, reviewers):  # noqa: F811
    person, other = reviewers
    path = BASE + f"applications/{screened['id']}/"
    assert person[1].get(path).status_code == 404
    assert ask(hr[1], person, screened).json() == {'moved': 1}
    assert shown(person[1], screened) == ('approval_pending', None, str(person[2]), 'pending', None)
    assert lines(person[1]) == [('approval', 1)] and lines(other[1]) == lines(hr[1]) == []
    assert answer(other[1], screened).status_code == 404  # Somebody else does not even see the candidate.
    assert answer(hr[1], screened).status_code == 403
    request = {'request_id': str(uuid4())}
    assert answer(person[1], screened, **request).json() == {'step': 'schedule_pending'}
    assert answer(person[1], screened, **request).json() == {'step': 'schedule_pending'}  # A retry does nothing twice.
    assert answer(person[1], screened).status_code == 409
    assert shown(hr[1], screened) == ('schedule_pending', 1, str(person[2]), 'approved', None)
    assert lines(person[1]) == []
    titles = {row['subject'].split(':')[0] for row in fetch_all('SELECT subject FROM email_outbox WHERE application_id=%s', (screened['id'],))}
    assert titles >= {'Interview approval needed', 'Interview approved'}


def test_no_needs_a_reason_and_returns_to_hr(screened, hr, reviewers):  # noqa: F811
    person = reviewers[0]
    ask(hr[1], person, screened)
    assert answer(person[1], screened, 'declined').status_code == 400
    assert answer(person[1], screened, 'declined', reason='  ').status_code == 400
    assert step(screened) == 'approval_pending'
    assert answer(person[1], screened, 'declined', reason='Too junior').json() == {'step': 'screened'}
    assert shown(hr[1], screened) == ('screened', None, str(person[2]), 'declined', 'Too junior')
    assert ask(hr[1], reviewers[1], screened).status_code == 200  # HR may ask somebody else.
    assert shown(hr[1], screened)[2:] == (str(reviewers[1][2]), 'pending', None)


def test_hr_changes_who_approves(screened, hr, reviewers):  # noqa: F811
    first, second = reviewers
    ask(hr[1], first, screened)
    assert ask(hr[1], first, screened).json() == {'moved': 0}  # The same person is not asked twice.
    assert ask(hr[1], second, screened).json() == {'moved': 1}
    assert first[1].get(BASE + f"applications/{screened['id']}/").status_code == 404
    assert answer(first[1], screened).status_code == 404
    assert (lines(first[1]), lines(second[1])) == ([], [('approval', 1)])
    assert answer(second[1], screened).status_code == 200


def test_who_can_ask_and_who_can_be_asked(screened, hr, reviewers, staff):  # noqa: F811
    assert ask(reviewers[0][1], reviewers[1], screened).status_code == 403
    assert ask(hr[1], make_panel(staff), screened).status_code == 400  # Interviews, but does not review candidates.
    execute('UPDATE users SET is_active=false WHERE id=%s', (reviewers[1][0].id,))
    assert ask(hr[1], reviewers[1], screened).status_code == 400
    assert step(screened) == 'screened'
    # The power can be taken away after the question.
    assert ask(hr[1], reviewers[0], screened).status_code == 200
    execute('DELETE FROM user_permissions WHERE user_id=%s', (reviewers[0][0].id,))
    assert answer(reviewers[0][1], screened).status_code == 403


def test_hr_can_list_approvers_and_interviewers(staff, reviewers):  # noqa: F811
    client = staff(role='hr', permissions={'candidates.manage'})[1]
    assert [client.get('/api/v1/people/directory/', {'permission': key}).status_code for key in ('reviews.do', 'interviews.take')] == [200, 200]
    assert client.get('/api/v1/people/directory/').status_code == 403
    other = staff(role='employee', permissions={'reviews.do'})[1]
    assert other.get('/api/v1/people/directory/', {'permission': 'reviews.do'}).status_code == 403


def test_several_people_are_asked_together_or_not_at_all(submit, hr, reviewers):  # noqa: F811
    job, first = submit()
    _, second = submit(job, email='second@example.test')
    execute("UPDATE applications SET step='screened' WHERE id=%s", (first['id'],))
    assert ask(hr[1], reviewers[0], first, second).status_code == 409
    assert (step(first), step(second)) == ('screened', 'applied')
    execute("UPDATE applications SET step='screened'")
    assert ask(hr[1], reviewers[0], first, second).json() == {'moved': 2}
    assert lines(reviewers[0][1]) == [('approval', 2)]
    assert ask(hr[1], reviewers[0], first, first).status_code == 400


def test_the_call_can_name_the_approver(shortlisted, hr, reviewers):  # noqa: F811
    person = reviewers[1]
    path = f"applications/{shortlisted['id']}/calls/"
    assert post(hr[1], path, {'outcome': 'no_answer', 'approver_id': str(person[2])}).status_code == 400
    assert post(hr[1], path, {'outcome': 'connected', 'recommendation': 'reject', 'approver_id': str(person[2])}).status_code == 400
    assert post(hr[1], path, {'outcome': 'connected', 'recommendation': 'proceed', 'approver_id': str(uuid4())}).status_code == 400
    assert fetch_one('SELECT COUNT(*) AS n FROM screening_calls')['n'] == 0
    assert post(hr[1], path, {'outcome': 'connected', 'recommendation': 'proceed', 'expected_pay': 700000,
                              'approver_id': str(person[2])}).status_code == 200
    assert step(shortlisted) == 'approval_pending'
    # The approver decides about the candidate, but pay stays with HR.
    assert person[1].get(BASE + path).status_code == 403
    assert answer(person[1], shortlisted).status_code == 200


def test_rejecting_ends_the_question_and_bringing_back_asks_again(screened, hr, reviewers):  # noqa: F811
    person = reviewers[0]
    ask(hr[1], person, screened)
    assert move(hr[1], screened, 'approval_pending', 'rejected', reason='Position filled').status_code == 200
    assert lines(person[1]) == []
    assert answer(person[1], screened).status_code == 404
    assert move(hr[1], screened, 'rejected', 'back').status_code == 200
    assert shown(hr[1], screened)[:4] == ('approval_pending', None, str(person[2]), 'pending')
    assert move(hr[1], screened, 'approval_pending', 'withdrawn').status_code == 200
    execute('DELETE FROM user_permissions WHERE user_id=%s', (person[0].id,))
    assert move(hr[1], screened, 'withdrawn', 'back').status_code == 200
    assert step(screened) == 'screened'


def test_an_application_has_one_open_question(screened, hr, reviewers):  # noqa: F811
    ask(hr[1], reviewers[0], screened)
    ask(hr[1], reviewers[1], screened)
    assert [row['status'] for row in fetch_all('SELECT status FROM interview_approvals ORDER BY asked_at')] == ['withdrawn', 'pending']


def test_migration_0028_goes_back(screened, hr, reviewers):  # noqa: F811
    from .test_steps_migration import SCRIPTS
    ask(hr[1], reviewers[0], screened)
    with connection.cursor() as cursor:
        cursor.execute('SET CONSTRAINTS ALL IMMEDIATE')
        cursor.execute((SCRIPTS / '0028_interview_approval_down.sql').read_text(encoding='utf-8'))
        assert step(screened) == 'screened'
        cursor.execute((SCRIPTS / '0028_interview_approval.sql').read_text(encoding='utf-8'))


# ---------- a booked interview ----------
def test_hr_without_the_permission_changes_a_booked_interview_but_does_not_book_or_cancel(setup_interviews, admin, staff):  # noqa: F811
    data = setup_interviews
    interview = schedule(admin, data)
    hr = staff(role='hr', permissions={'candidates.manage'})
    third = make_panel(staff)
    start = timezone.now() + timedelta(days=4)
    values = {'starts_at': start.isoformat(), 'ends_at': (start + timedelta(minutes=45)).isoformat(), 'reason': 'Clash',
              'expected_revision': 1}
    path = f"interviews/{interview['id']}/"
    assert post(data['panel'][0][1], path + 'reschedule/', values).status_code == 403
    response = post(hr[1], path + 'reschedule/', {**values, 'panel_ids': [str(third[2])]})
    assert response.status_code == 200, response.content
    assert (response.json()['panel_ids'], response.json()['revision']) == ([str(third[2])], 2)
    assert post(hr[1], path + 'reschedule/', {**values, 'panel_ids': [str(third[2])]}).status_code == 409  # An old page.
    assert post(hr[1], path + 'cancel/', {'reason': 'Clash', 'expected_revision': 2}).status_code == 403
    assert post(hr[1], f"applications/{data['application']['id']}/interviews/", booking(data)).status_code == 403
    assert step(data['application']) == 'scheduled'

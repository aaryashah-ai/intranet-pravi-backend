"""Assigning chosen resumes, and changing who interviews when an interview moves."""
from uuid import uuid4

import pytest

from apps.common.db.queries import execute, fetch_all, fetch_one
from .test_interviews import booking, make_panel, post, schedule, setup_interviews, to_schedule  # noqa: F401
from .test_reviews import make_reviewer, reviewers, send  # noqa: F401

pytestmark = pytest.mark.django_db
PATH = 'reviews/assign-selected/'


def share(reviewer, *applications):
    return {'reviewer_id': str(reviewer[2]), 'application_ids': [str(row['id']) for row in applications]}


@pytest.fixture
def three(reviewers, submit, admin):  # noqa: F811
    job, first = submit()
    rows = [first, *(submit(job, email=f'person{n}@example.test')[1] for n in range(2))]
    send(admin[1], reviewers[0], *rows)
    return rows


def reviewer_of(application):
    return fetch_one("SELECT reviewer_id FROM reviews WHERE application_id=%s AND status='pending'", (application['id'],))['reviewer_id']


def test_chosen_resumes_go_to_any_reviewer_and_the_rest_stay(reviewers, three, admin, staff):  # noqa: F811
    other = make_reviewer(staff)
    values = {'request_id': str(uuid4()), 'shares': [share(other, three[0]), share(reviewers[1], three[1])]}
    response = post(admin[1], PATH, values)
    assert response.status_code == 200, response.content
    assert (response.json()['assigned'], response.json()['unchanged']) == (2, 0)
    assert [reviewer_of(row) for row in three] == [other[2], reviewers[1][2], reviewers[0][2]]
    assert post(admin[1], PATH, values).json() == response.json()  # A retry does nothing twice.
    again = post(admin[1], PATH, {'shares': [share(other, three[0])]}).json()
    assert (again['assigned'], again['unchanged']) == (0, 1)


def test_bad_assignments_change_nothing(reviewers, three, admin, staff):  # noqa: F811
    before = [reviewer_of(row) for row in three]
    helper = reviewers[1]
    not_a_reviewer = make_panel(staff)
    assert post(admin[1], PATH, {'shares': [share(helper, three[0]), share(reviewers[0], three[0])]}).status_code == 400
    assert post(admin[1], PATH, {'shares': [share(helper)]}).status_code == 400
    assert post(admin[1], PATH, {'shares': [share(not_a_reviewer, three[0])]}).status_code == 400
    assert post(admin[1], PATH, {'shares': [share(helper, three[0], {'id': uuid4()})]}).status_code == 404
    assert post(helper[1], PATH, {'shares': [share(helper, three[0])]}).status_code == 403
    execute("UPDATE applications SET step='screened' WHERE id=%s", (three[2]['id'],))
    assert post(admin[1], PATH, {'shares': [share(helper, three[0], three[2])]}).status_code == 409
    assert [reviewer_of(row) for row in three] == before


def move(admin, data, interview, **values):
    times = {key: value for key, value in booking(data).items() if key.endswith('_at')}
    return post(admin[1], f"interviews/{interview['id']}/reschedule/",
                {**times, 'reason': 'New time', 'expected_revision': interview['revision'], **values})


def test_moving_an_interview_can_change_who_interviews(setup_interviews, admin, staff):  # noqa: F811
    data = setup_interviews
    interview = schedule(admin, data)
    kept, removed, added = data['panel'][0], data['panel'][1], make_panel(staff)
    response = move(admin, data, interview, panel_ids=[str(kept[2]), str(added[2])])
    assert response.status_code == 200, response.content
    assert set(response.json()['panel_ids']) == {str(kept[2]), str(added[2])}
    path = f"/api/v1/recruitment/interviews/{interview['id']}/"
    assert (added[1].get(path).status_code, removed[1].get(path).status_code) == (200, 404)
    titles = {row['user_id']: row['title'] for row in fetch_all('SELECT user_id,title FROM notifications ORDER BY created_at')}
    assert titles[removed[0].id].startswith('You no longer take this interview: ')
    assert titles[added[0].id].startswith('Interview rescheduled: ') and ', round 1, ' in titles[added[0].id]
    # The portal adds the name for people who may see the candidate.
    name = fetch_one('SELECT full_name FROM candidates')['full_name']
    assert not any(name in title for title in titles.values())
    # The email says it, but only goes out once the interview is in the calendar (test_automatic_emails.py).
    assert not fetch_one('SELECT id FROM email_outbox WHERE to_email=%s', (added[0].email,))


def test_moving_without_a_panel_keeps_it_and_bad_panels_are_refused(setup_interviews, admin, staff):  # noqa: F811
    data = setup_interviews
    interview = schedule(admin, data)
    first = str(data['panel'][0][2])
    outsider = str(make_reviewer(staff)[2])
    assert move(admin, data, interview, panel_ids=[first, first]).status_code == 400
    assert move(admin, data, interview, panel_ids=[outsider]).status_code == 404
    assert move(admin, data, interview, panel_ids=[]).status_code == 422
    assert set(move(admin, data, interview).json()['panel_ids']) == set(interview['panel_ids'])


def test_new_interviewer_must_be_free(setup_interviews, admin, staff, submit):  # noqa: F811
    data = setup_interviews
    interview = schedule(admin, data)
    busy = make_panel(staff)
    _, second = submit(data['job'], email='second@example.test')
    to_schedule(second)
    schedule(admin, {**data, 'application': second, 'panel': [busy]})
    assert move(admin, data, interview, panel_ids=[str(busy[2])]).status_code == 409

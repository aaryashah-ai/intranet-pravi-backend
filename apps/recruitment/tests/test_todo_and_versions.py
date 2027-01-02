"""Job versions, the HR owner of a job, and everybody's own to-do list."""
from datetime import timedelta
from uuid import uuid4

import pytest
from django.utils import timezone

from apps.common.db.queries import execute, fetch_one
from .test_interviews import (  # noqa: F401
    confirm, finish, make_panel, post, schedule, setup_interviews,
)
from .test_reviews import make_reviewer, move, patch, pending, reviewers, send  # noqa: F401
from .test_screening_workflow import hr  # noqa: F401
from .test_steps import put_at

pytestmark = pytest.mark.django_db
BASE = '/api/v1/recruitment/'


def todo(client):
    response = client.get(BASE + 'todo/')
    assert response.status_code == 200, response.content
    return response.json()


def kinds(client):
    return [(row['kind'], row['count']) for row in todo(client) if row['kind'] != 'posting']


# ---------- versions ----------
def version(client, job, **values):
    body = {key: job[key] for key in ('title', 'location', 'description', 'department_id')}
    return client.post(f"{BASE}jobs/{job['id']}/versions/", {**body, 'slug': 'again-' + uuid4().hex[:8], **values},
                       content_type='application/json')


def test_versions_are_numbered_and_keep_their_own_candidates(admin, make_job, submit):
    first = make_job()
    submit(first)
    second = version(admin[1], first)
    assert second.status_code == 201, second.content
    third = version(admin[1], second.json(), title='Senior Engineer').json()  # Opened from version 2, still the same job.
    assert [(row['version_of'], row['version_no'], row['candidate_count']) for row in (second.json(), third)] == [
        (first['id'], 2, 0), (first['id'], 3, 0)]
    assert (first['version_of'], first['version_no']) == (None, 1)
    assert admin[1].get(f"{BASE}jobs/{first['id']}/").json()['candidate_count'] == 1
    channels = admin[1].get(f"{BASE}jobs/{third['id']}/channels/").json()
    assert {row['status'] for row in channels} == {'to_post'}


def test_version_needs_permission_and_an_existing_job(admin, make_job, staff):
    job = make_job()
    assert version(staff(role='hr', permissions={'candidates.manage'})[1], job).status_code == 403
    assert version(admin[1], {**job, 'id': str(uuid4())}).status_code == 404


def test_job_dates_run_from_first_opening_to_closing(admin, make_job, submit):
    job = make_job(status='draft', live=False)
    path = f"{BASE}jobs/{job['id']}/"

    def dates(status):
        row = admin[1].patch(path, {'status': status}, content_type='application/json').json()
        return row['opened_at'], row['closed_at']
    assert (job['opened_at'], job['closed_at']) == (None, None)
    opened, closed = dates('open')
    assert opened and closed is None
    assert dates('closed')[0] == opened
    row = admin[1].get(path).json()
    assert row['closed_at'] and dates('open') == (opened, None)  # Open again since the first day.
    _, application = submit()
    shown = admin[1].get(BASE + f"applications/{application['id']}/").json()
    assert shown['job_opened_at'] and shown['job_closed_at'] is None


def test_same_person_can_apply_to_a_new_version(admin, make_job, submit, manager):
    first = make_job()
    submit(first)
    second = version(admin[1], first, status='open', hiring_manager_id=str(manager[2])).json()
    assert patch(admin[1], f"jobs/{second['id']}/channels/career_page/", {'status': 'live'}).status_code == 200
    submit(second)
    assert fetch_one('SELECT COUNT(*) AS n FROM applications')['n'] == 2


# ---------- manager and HR owner ----------
def test_a_job_opens_only_with_a_manager_who_can_shortlist(admin, make_job, staff):
    job = make_job(status='draft', live=False, hiring_manager_id=None)
    path = f"jobs/{job['id']}/"
    assert patch(admin[1], path, {'status': 'open'}).status_code == 400
    cannot = str(make_panel(staff)[2])
    assert patch(admin[1], path, {'status': 'open', 'hiring_manager_id': cannot}).status_code == 400
    can = str(make_reviewer(staff)[2])
    assert patch(admin[1], path, {'status': 'open', 'hiring_manager_id': can}).status_code == 200
    assert patch(admin[1], path, {'hiring_manager_id': None}).status_code == 400
    # Jobs that were open without a manager before this rule can still be edited.
    execute('UPDATE jobs SET hiring_manager_id=NULL')
    assert patch(admin[1], path, {'title': 'New title'}).status_code == 200


def test_hr_owner_defaults_to_the_hr_person_who_adds_the_job(admin, make_job, hr, staff, department, manager):  # noqa: F811
    assert make_job()['hr_owner_id'] is None  # A super admin added it.
    response = hr[1].post(BASE + 'jobs/', {'slug': 'own', 'title': 'Own', 'department_id': str(department), 'location': 'Office',
                                           'description': 'Build', 'hiring_manager_id': str(manager[2])}, content_type='application/json')
    job = response.json()
    assert job['hr_owner_id'] == str(hr[0].id)
    other, _ = staff(role='hr')
    assert patch(admin[1], f"jobs/{job['id']}/", {'hr_owner_id': str(other.id)}).json()['hr_owner_id'] == str(other.id)
    assert patch(admin[1], f"jobs/{job['id']}/", {'hr_owner_id': str(manager[0].id)}).status_code == 400


# ---------- to-do ----------
def test_todo_goes_to_the_owner_and_covers_missing_owners(admin, submit, hr, staff):  # noqa: F811
    job, _ = submit()
    other = staff(role='hr')
    # Nobody owns the job yet, so every HR person sees it. Admins and super admins only get their own jobs.
    assert kinds(hr[1]) == kinds(other[1]) == [('applied', 1)]
    assert kinds(admin[1]) == []
    execute('UPDATE jobs SET hr_owner_id=%s', (hr[0].id,))
    assert (kinds(hr[1]), kinds(other[1])) == ([('applied', 1)], [])
    execute('DELETE FROM user_permissions WHERE user_id=%s', (hr[0].id,))
    assert kinds(other[1]) == [('applied', 1)]
    assert kinds(staff(role='employee', permissions=set())[1]) == []


def test_every_hr_step_has_its_own_line_and_dormant_ones_have_none(submit, hr, settings):  # noqa: F811
    _, application = submit()
    lines = {'applied': 'applied', 'screening_pending': 'screening', 'screened': 'screened', 'schedule_pending': 'schedule',
             'feedback_submitted': 'decide',
             'call_pending': 'offer_call', 'called': 'offer_email', 'offer_sent': 'offer_answer', 'on_hold': 'on_hold', 'accepted': 'onboarding_start'}
    from .test_steps import STORED
    for name in STORED:
        put_at(application, name)
        assert kinds(hr[1]) == ([(lines[name], 1)] if name in lines else []), name
    settings.ONBOARDING_MODE = 'off'
    put_at(application, 'accepted')
    assert kinds(hr[1]) == [('joining', 1)]
    execute('UPDATE applications SET joining_on=current_date+5')
    assert kinds(hr[1]) == []  # Nothing to do before the joining date.
    execute('UPDATE applications SET joining_on=current_date-1')
    assert kinds(hr[1]) == [('joining', 1)]
    execute('UPDATE applications SET joined_at=now()')
    assert kinds(hr[1]) == []


def test_lines_group_per_version_and_round_and_name_the_longest_waiting(submit, hr):  # noqa: F811
    job, first = submit()
    _, second = submit(job, email='second@example.test', full_name='Second Person')
    _, third = submit(job, email='third@example.test')
    for application, round, days in ((first, 1, 1), (second, 1, 5), (third, 2, 3)):
        put_at(application, 'feedback_submitted', round=round)
        execute("UPDATE applications SET step_since=now()-%s*interval '1 day' WHERE id=%s", (days, application['id']))
    rows = [row for row in todo(hr[1]) if row['kind'] != 'posting']
    assert [(row['round'], row['count'], row['application_id']) for row in rows] == [
        (1, 2, str(second['id'])), (2, 1, str(third['id']))]
    assert (rows[0]['candidate_name'], rows[0]['job_title'], rows[0]['version_no'], rows[0]['versions']) == ('Second Person', 'Engineer', 1, 1)


def test_call_back_appears_on_its_day(submit, hr):  # noqa: F811
    _, application = submit()
    put_at(application, 'screening_pending')
    assert post(hr[1], f"applications/{application['id']}/calls/", {
        'outcome': 'call_back', 'callback_at': (timezone.now() + timedelta(days=3)).isoformat()}).status_code == 200
    assert kinds(hr[1]) == []
    execute('UPDATE screening_calls SET callback_at=now()')
    assert kinds(hr[1]) == [('callback', 1)]


def test_failed_offer_email_is_its_own_line(submit, hr):  # noqa: F811
    _, application = submit()
    put_at(application, 'called')
    assert post(hr[1], f"applications/{application['id']}/offer-email/", {'subject': 'Offer', 'body': 'Hello'}).status_code == 202
    assert kinds(hr[1]) == [('offer_answer', 1)]
    execute("UPDATE email_outbox SET status='failed'")
    assert kinds(hr[1]) == [('offer_email_failed', 1)]


def test_manager_scheduler_and_interviewer_lines(setup_interviews, admin, staff, hr, submit, reviewers):  # noqa: F811
    data = setup_interviews
    _, resume = submit(data['job'], email='resume@example.test')
    send(admin[1], reviewers[0], resume)
    assert kinds(reviewers[0][1]) == [('shortlist', 1)]
    assert kinds(reviewers[1][1]) == []
    scheduler = staff(role='employee', permissions={'interviews.schedule'})[1]
    # HR books for the jobs they are in charge of.
    assert kinds(hr[1]) == [('schedule', 1)]
    lead = staff(role='hr')
    execute('UPDATE jobs SET hr_owner_id=%s WHERE id=%s', (lead[0].id, data['job']['id']))
    assert kinds(hr[1]) == []
    assert kinds(lead[1]) == [('schedule', 1)]
    execute('UPDATE jobs SET hr_owner_id=NULL WHERE id=%s', (data['job']['id'],))
    assert kinds(scheduler) == kinds(admin[1]) == [('schedule', 1)]
    interview = schedule(admin, data)
    interviewer = data['panel'][0][1]
    row, = todo(interviewer)
    assert (row['kind'], row['interview_id'], row['round']) == ('interview', interview['id'], 1)
    assert kinds(scheduler) == []
    finish(interview)
    assert kinds(interviewer) == [('confirm', 1)]
    assert confirm(data, interview).status_code == 200
    assert kinds(interviewer) == kinds(data['panel'][1][1]) == [('feedback', 1)]
    assert post(interviewer, f"interviews/{interview['id']}/skips/", {'reason': 'On leave'}).status_code == 201
    row, = [row for row in todo(admin[1]) if row['kind'] == 'skip_request']
    assert (row['interview_id'], row['application_id']) == (interview['id'], str(data['application']['id']))
    assert kinds(scheduler) == []


def test_interviews_of_today_come_first_and_distant_ones_wait(setup_interviews, admin, staff, submit):  # noqa: F811
    data = setup_interviews
    schedule(admin, data)
    client = data['panel'][0][1]
    execute("UPDATE interviews SET starts_at=now()+interval '30 days',ends_at=now()+interval '31 days'")
    assert kinds(client) == []
    execute("UPDATE interviews SET starts_at=now()+interval '3 days',ends_at=now()+interval '73 hours'")
    execute("INSERT INTO user_permissions (user_id,permission_id,granted_by) SELECT %s,id,%s FROM permissions WHERE key IN ('reviews.do','my_reviews.update')",
            (data['panel'][0][0].id, admin[0].id))
    _, resume = submit(data['job'], email='resume@example.test')
    send(admin[1], data['panel'][0], resume)
    assert [kind for kind, _ in kinds(client)] == ['shortlist', 'interview']
    execute("UPDATE interviews SET starts_at=now(),ends_at=now()+interval '1 hour'")
    assert [kind for kind, _ in kinds(client)] == ['interview', 'shortlist']


def test_postings_that_are_not_live(make_job, hr):  # noqa: F811
    job = make_job()
    make_job(status='draft', live=False)
    row, = todo(hr[1])
    assert (row['kind'], row['job_id'], row['count'], row['step']) == ('posting', job['id'], 2, None)

from datetime import timedelta
from uuid import UUID, uuid4
import io
import json
import pytest
from django.core.management import call_command
from apps.common.db.queries import execute, fetch_all, fetch_one

pytestmark = pytest.mark.django_db
BASE = '/api/v1/recruitment/'


def post(client, path, values):
    return client.post(BASE + path, {'request_id': str(uuid4()), **values}, content_type='application/json')


def patch(client, path, values):
    return client.patch(BASE + path, values, content_type='application/json')


def make_reviewer(staff):
    actor, client = staff(role='employee', permissions={'reviews.do'})
    employee_id = fetch_one("INSERT INTO employees (user_id,job_title,joined_on) VALUES (%s,'Engineer','2020-01-01') RETURNING id", (actor.id,))['id']
    return actor, client, employee_id


def send(client, reviewer, *applications):
    """HR sends resumes to a manager."""
    response = post(client, 'reviews/assign-selected/', {
        'shares': [{'reviewer_id': str(reviewer[2]), 'application_ids': [str(row['id']) for row in applications]}]})
    assert response.status_code == 200, response.content
    return response.json()


def move(client, application, from_step, to, **values):
    return post(client, 'moves/', {'application_ids': [str(application['id'])], 'from_step': from_step, 'to': to, **values})


def step(application):
    return fetch_one('SELECT step FROM applications WHERE id=%s', (application['id'],))['step']


@pytest.fixture
def reviewers(staff):
    return make_reviewer(staff), make_reviewer(staff)


@pytest.fixture
def pending(reviewers, submit, admin):
    """One new application, already sent to the first reviewer."""
    job, application = submit()
    send(admin[1], reviewers[0], application)
    return job, application


def test_new_resumes_wait_for_hr_and_then_for_the_manager(reviewers, submit, admin):
    main, helper = reviewers
    job, first = submit()
    others = [submit(job, email=f'synthetic{number}@example.test')[1] for number in range(3)]
    assert fetch_one('SELECT COUNT(*) AS n FROM reviews')['n'] == 0
    assert {step(row) for row in (first, *others)} == {'applied'}
    assert send(admin[1], main, first, *others)['assigned'] == 4
    waiting = fetch_all("SELECT * FROM reviews WHERE status='pending'")
    assert all(row['due_at'] - row['assigned_at'] == timedelta(hours=24) for row in waiting)
    assert {step(row) for row in (first, *others)} == {'shortlist_pending'}
    # Handing some of them to somebody else leaves the rest alone.
    assert send(admin[1], helper, *others[:2])['assigned'] == 2
    assert main[1].get(BASE + 'reviews/mine/').json()['total'] == helper[1].get(BASE + 'reviews/mine/').json()['total'] == 2
    listed = admin[1].get(BASE + 'applications/').json()['items']
    assert sorted(row['reviewer_id'] for row in listed) == sorted([str(main[2])] * 2 + [str(helper[2])] * 2)


@pytest.mark.parametrize('changes,status', [({'review_hours': None},400), ({'review_hours': 0},422),
    ({'screening_call': True},422), ({'main_reviewer_id': str(uuid4())},422)])
def test_settings_validation(admin, changes, status):
    assert patch(admin[1], 'settings/recruitment/', changes).status_code == status


def test_settings_roles_noop_and_deadlines(pending, admin, staff):
    old_due = fetch_one('SELECT due_at FROM reviews')['due_at']
    assert patch(admin[1], 'settings/recruitment/', {'review_hours': 48}).status_code == 200
    assert fetch_one('SELECT due_at FROM reviews')['due_at'] == old_due
    _, delegated = staff(role='admin', permissions={'reviews.assign'})
    assert delegated.get(BASE + 'settings/recruitment/').status_code == 200
    assert patch(delegated, 'settings/recruitment/', {'review_hours': 2}).status_code == 403
    count = fetch_one('SELECT COUNT(*) AS n FROM audit_events')['n']
    assert patch(admin[1], 'settings/recruitment/', {}).status_code == 200
    assert fetch_one('SELECT COUNT(*) AS n FROM audit_events')['n'] == count


@pytest.mark.parametrize('decision,target', [('shortlist','screening_pending'), ('not_shortlist','rejected')])
def test_review_decisions_are_owned_atomic_and_idempotent(reviewers, pending, decision, target, admin):
    _, application = pending
    review = fetch_one('SELECT * FROM reviews')
    payload = {'request_id': str(uuid4()), 'decision': decision, 'reason': 'Synthetic private comment'}
    assert post(reviewers[1][1], f"reviews/{review['id']}/decision/", payload).status_code == 404
    assert post(admin[1], f"reviews/{review['id']}/decision/", payload).status_code == 404
    response = post(reviewers[0][1], f"reviews/{review['id']}/decision/", payload)
    assert response.status_code == 200, response.content
    assert response.json()['reason'] == 'Synthetic private comment'
    assert step(application) == target
    assert post(reviewers[0][1], f"reviews/{review['id']}/decision/", payload).status_code == 200
    assert post(reviewers[0][1], f"reviews/{review['id']}/decision/", {'decision': decision}).status_code == 409
    assert post(reviewers[0][1], f"reviews/{review['id']}/decision/", {**payload, 'reason':'changed'}).status_code == 409
    assert fetch_one("SELECT COUNT(*) AS n FROM email_outbox WHERE dedupe_key LIKE 'rejection:%%'")['n'] == 0
    audits = fetch_all("SELECT new_value FROM audit_events WHERE entity='applications'")
    assert 'Synthetic private comment' not in json.dumps(audits)


def test_review_job_selector_lists_open_jobs_only(reviewers, submit, make_job):
    submit()
    make_job(status='draft', live=False)
    options = reviewers[0][1].get(BASE + 'review-jobs/')
    assert options.status_code == 200 and options.json()['total'] == 1
    assert 'candidate_count' not in options.content.decode()


def test_other_role_goes_to_screening_for_that_job(reviewers, pending, admin, make_job):
    job, application = pending
    target = make_job()
    review = fetch_one("SELECT id FROM reviews WHERE status='pending'")
    response = post(reviewers[0][1], f"reviews/{review['id']}/decision/", {'decision':'other_role','suggested_job_id':target['id']})
    assert response.status_code == 200, response.content
    assert fetch_one('SELECT job_id,step FROM applications') == {'job_id': UUID(target['id']), 'step': 'screening_pending'}
    history = reviewers[0][1].get(BASE + f"applications/{application['id']}/history/").json()
    assert history['original_job_id'] == job['id'] and len(history['job_moves']) == 1
    assert [row['to_stage'] for row in history['stages']] == ['applied', 'shortlist_pending', 'shortlisted', 'screening_pending']


def test_other_role_missing_invalid_or_existing_application(reviewers, pending, submit):
    first, application = pending
    second, _ = submit(email='applicant@example.test')
    review = fetch_one("SELECT id FROM reviews WHERE application_id=%s", (application['id'],))
    path = f"reviews/{review['id']}/decision/"
    assert post(reviewers[0][1], path, {'decision':'other_role'}).status_code == 400
    assert post(reviewers[0][1], path, {'decision':'shortlist','suggested_job_id':second['id']}).status_code == 400
    assert post(reviewers[0][1], path, {'decision':'other_role','suggested_job_id':first['id']}).status_code == 400
    assert post(reviewers[0][1], path, {'decision':'other_role','suggested_job_id':second['id']}).status_code == 409
    assert fetch_one('SELECT COUNT(*) AS n FROM application_job_moves')['n'] == 0
    assert fetch_one('SELECT status FROM reviews WHERE id=%s', (review['id'],))['status'] == 'pending'


def test_overdue_reminders_once_and_notifications_are_private(pending, staff, admin):
    hr, hr_client = staff(role='hr')
    outsider, outsider_client = staff(role='employee', permissions=set())
    execute("UPDATE reviews SET assigned_at=now()-interval '2 days',due_at=now()-interval '1 day'")
    call_command('remind_overdue_reviews', stdout=io.StringIO())
    call_command('remind_overdue_reviews', stdout=io.StringIO())
    # The super admin also holds the HR assignment power; recipients follow powers, not role names.
    assert fetch_one("SELECT COUNT(*) AS n FROM email_outbox WHERE dedupe_key LIKE '%%:late:%%'")['n'] == 3
    assert fetch_one('SELECT reminded_at FROM reviews')['reminded_at'] is not None
    inbox = hr_client.get('/api/v1/notifications/', {'unread':True})
    assert inbox.status_code == 200 and inbox.json()['total'] == 1
    notification_id = inbox.json()['items'][0]['id']
    assert outsider_client.post(f'/api/v1/notifications/{notification_id}/read/').status_code == 404
    assert hr_client.post(f'/api/v1/notifications/{notification_id}/read/').status_code == 200
    assert hr_client.post(f'/api/v1/notifications/{notification_id}/read/').status_code == 200
    assert hr_client.get('/api/v1/notifications/', {'unread':True}).json()['total'] == 0


def test_reading_all_leaves_later_and_other_peoples_notifications(staff):
    hr, hr_client = staff(role='hr')
    other, other_client = staff(role='employee', permissions=set())
    for number, (person, minutes) in enumerate([(hr, 3), (hr, 2), (hr, 1), (other, 5)]):
        execute("""INSERT INTO notifications (dedupe_key,user_id,kind,title,link,created_at)
            VALUES (%s,%s,'recruitment','Resume to review','/recruitment/',now()-make_interval(mins=>%s))""",
            (f'read-all:{number}', person.id, minutes))
    latest, seen, _ = hr_client.get('/api/v1/notifications/').json()['items']
    path = '/api/v1/notifications/read-all/'
    body = {'newest_id': seen['id']}
    assert other_client.post(path, body, content_type='application/json').status_code == 404
    answer = hr_client.post(path, body, content_type='application/json')
    assert answer.status_code == 200 and answer.json() == {'read': 2}
    unread = hr_client.get('/api/v1/notifications/', {'unread':True}).json()['items']
    assert [item['id'] for item in unread] == [latest['id']]
    assert other_client.get('/api/v1/notifications/', {'unread':True}).json()['total'] == 1


def test_no_late_reminder_after_they_withdrew(pending, admin):
    _, application = pending
    execute("UPDATE reviews SET assigned_at=now()-interval '2 days',due_at=now()-interval '1 day'")
    assert move(admin[1], application, 'shortlist_pending', 'withdrawn').status_code == 200
    assert fetch_one('SELECT status FROM reviews')['status'] == 'withdrawn'
    call_command('remind_overdue_reviews', stdout=io.StringIO())
    assert fetch_one("SELECT COUNT(*) AS n FROM email_outbox WHERE dedupe_key LIKE '%%:late:%%'")['n'] == 0


def test_no_recipient_does_not_consume_the_only_reminder(pending,admin):
    execute("UPDATE reviews SET assigned_at=now()-interval '2 days',due_at=now()-interval '1 day'")
    execute('DELETE FROM user_permissions')
    call_command('remind_overdue_reviews',stdout=io.StringIO())
    assert fetch_one('SELECT reminded_at FROM reviews')['reminded_at'] is None
    execute("INSERT INTO user_permissions (user_id,permission_id,granted_by) SELECT %s,id,%s FROM permissions WHERE key IN ('reviews.assign','review_assignments.create')",(admin[0].id,admin[0].id))
    call_command('remind_overdue_reviews',stdout=io.StringIO())
    assert fetch_one('SELECT reminded_at FROM reviews')['reminded_at'] is not None


def test_phase_four_permissions_and_csrf(staff, submit, admin):
    job, application = submit()
    _, client = staff(role='employee', permissions=set())
    assert client.get(BASE + 'settings/recruitment/').status_code == 403
    assert client.get(BASE + 'reviews/mine/').status_code == 403
    assert client.get(BASE + 'review-jobs/').status_code == 403
    assert client.get(BASE + f"applications/{application['id']}/history/").status_code == 404
    assert move(client, application, 'applied', 'rejected').status_code == 403
    _, csrf_client = staff(role='super_admin', csrf=True)
    assert patch(csrf_client, 'settings/recruitment/', {'review_hours':12}).status_code == 403

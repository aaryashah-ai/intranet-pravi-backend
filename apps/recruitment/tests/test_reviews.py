from datetime import timedelta
from uuid import uuid4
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


@pytest.fixture
def reviewers(staff, admin):
    main, helper = make_reviewer(staff), make_reviewer(staff)
    response = patch(admin[1], 'settings/recruitment/', {'main_reviewer_id': str(main[2]), 'helper_reviewer_id': str(helper[2])})
    assert response.status_code == 200, response.content
    return main, helper


def test_auto_assign_and_snapshot_split_of_seven(reviewers, submit, admin):
    main, helper = reviewers
    job, first = submit()
    ids = [str(first['id'])]
    for number in range(6):
        _, row = submit(job, email=f'synthetic{number}@example.test')
        ids.append(str(row['id']))
    assert main[1].get(BASE + 'reviews/mine/').json()['total'] == 7
    pending = fetch_all("SELECT * FROM reviews WHERE status='pending'")
    assert all(row['assigned_by'] is None for row in pending)
    assert all(row['due_at'] - row['assigned_at'] == timedelta(hours=24) for row in pending)
    assert fetch_one("SELECT COUNT(*) AS n FROM applications WHERE stage='in_review'")['n'] == 7
    payload = {'request_id': str(uuid4()), 'job_id': job['id'], 'main_application_ids': ids[:4], 'helper_application_ids': ids[4:]}
    response = post(admin[1], 'reviews/assign/', payload)
    assert response.status_code == 200, response.content
    assert response.json()['assigned'] == 3 and response.json()['unchanged'] == 4
    assert main[1].get(BASE + 'reviews/mine/').json()['total'] == 4
    assert helper[1].get(BASE + 'reviews/mine/').json()['total'] == 3
    assert post(admin[1], 'reviews/assign/', payload).json() == response.json()
    assert fetch_one('SELECT COUNT(*) AS n FROM reviews')['n'] == 10
    # Idempotency storage contains no contact/qualification or reviewer comment text.
    assert 'example.test' not in json.dumps(fetch_all('SELECT result FROM recruitment_commands'))
    main_due = {row['application_id']: row['due_at'] for row in pending}
    for row in fetch_all("SELECT * FROM reviews WHERE status='pending' AND reviewer_id=%s", (main[2],)):
        assert row['due_at'] == main_due[row['application_id']]


def test_pool_requires_complete_snapshot_and_current_reviewers(reviewers, submit, admin):
    job, first = submit()
    _, second = submit(job, email='second@example.test')
    pool = admin[1].get(BASE + 'reviews/pool/', {'job_id': job['id']})
    assert pool.status_code == 200 and len(pool.json()) == 2
    body = {'job_id': job['id'], 'main_application_ids': [str(first['id'])]}
    assert post(admin[1], 'reviews/assign/', body).status_code == 409
    body['main_application_ids'] = [str(first['id']), str(first['id'])]
    assert post(admin[1], 'reviews/assign/', body).status_code == 400
    body['main_application_ids'] = [str(first['id']), str(second['id'])]
    execute('DELETE FROM user_permissions WHERE user_id=%s', (reviewers[0][0].id,))
    assert post(admin[1], 'reviews/assign/', body).status_code == 400


def test_unconfigured_or_revoked_reviewer_leaves_intake_applied(reviewers, submit):
    execute('DELETE FROM user_permissions WHERE user_id=%s', (reviewers[0][0].id,))
    _, application = submit()
    assert application['stage'] == 'applied'
    assert fetch_one('SELECT COUNT(*) AS n FROM reviews')['n'] == 0


@pytest.mark.parametrize('changes,status', [({'main_reviewer_id': None},400), ({'review_hours': None},400),
    ({'review_hours': 0},422), ({'screening_call': 'true'},422), ({'main_reviewer_id': str(uuid4())},400)])
def test_settings_validation(reviewers, admin, changes, status):
    assert patch(admin[1], 'settings/recruitment/', changes).status_code == status


def test_settings_roles_noop_and_deadlines(reviewers, submit, admin, staff):
    _, application = submit()
    old_due = fetch_one('SELECT due_at FROM reviews')['due_at']
    assert patch(admin[1], 'settings/recruitment/', {'review_hours': 48}).status_code == 200
    assert fetch_one('SELECT due_at FROM reviews')['due_at'] == old_due
    main = reviewers[0]
    assert patch(admin[1], 'settings/recruitment/', {'helper_reviewer_id': str(main[2])}).status_code == 400
    _, delegated = staff(role='admin', permissions={'reviews.assign'})
    assert delegated.get(BASE + 'settings/recruitment/').status_code == 200
    assert patch(delegated, 'settings/recruitment/', {'review_hours': 2}).status_code == 403
    count = fetch_one('SELECT COUNT(*) AS n FROM audit_events')['n']
    assert patch(admin[1], 'settings/recruitment/', {}).status_code == 200
    assert fetch_one('SELECT COUNT(*) AS n FROM audit_events')['n'] == count


@pytest.mark.parametrize('decision,target', [('shortlist','shortlisted'), ('not_shortlist','rejected')])
def test_review_decisions_are_owned_atomic_and_idempotent(reviewers, submit, decision, target, staff, admin):
    _, application = submit()
    review = fetch_one('SELECT * FROM reviews')
    payload = {'request_id': str(uuid4()), 'decision': decision, 'reason': 'Synthetic private comment'}
    assert post(reviewers[1][1], f"reviews/{review['id']}/decision/", payload).status_code == 404
    assert post(admin[1], f"reviews/{review['id']}/decision/", payload).status_code == 404
    response = post(reviewers[0][1], f"reviews/{review['id']}/decision/", payload)
    assert response.status_code == 200, response.content
    assert response.json()['reason'] == 'Synthetic private comment'
    assert fetch_one('SELECT stage FROM applications')['stage'] == target
    assert post(reviewers[0][1], f"reviews/{review['id']}/decision/", payload).status_code == 200
    assert post(reviewers[0][1], f"reviews/{review['id']}/decision/", {'decision': decision}).status_code == 409
    assert post(reviewers[0][1], f"reviews/{review['id']}/decision/", {**payload, 'reason':'changed'}).status_code == 409
    assert fetch_one("SELECT COUNT(*) AS n FROM email_outbox WHERE dedupe_key LIKE 'rejection:%%'")['n'] == 0
    audits = fetch_all("SELECT new_value FROM audit_events WHERE entity='applications'")
    assert 'Synthetic private comment' not in json.dumps(audits)


def test_screening_off_and_review_job_selector(reviewers, submit, admin, make_job):
    patch(admin[1], 'settings/recruitment/', {'screening_call': False})
    _, application = submit()
    draft = make_job(status='draft', live=False)
    options = reviewers[0][1].get(BASE + 'review-jobs/')
    assert options.status_code == 200 and options.json()['total'] == 1
    assert 'candidate_count' not in options.content.decode()
    review = fetch_one('SELECT id FROM reviews')
    assert post(reviewers[0][1], f"reviews/{review['id']}/decision/", {'decision': 'shortlist'}).status_code == 200
    assert fetch_one('SELECT stage FROM applications')['stage'] == 'interviewing'
    assert [row['to_stage'] for row in fetch_all('SELECT to_stage FROM stage_events ORDER BY id')] == ['applied','in_review','shortlisted','interviewing']


def test_other_role_moves_keep_all_four_jobs_and_original(reviewers, submit, admin, make_job):
    job, application = submit()
    original = job['id']
    for number in range(4):
        target = make_job()
        review = fetch_one("SELECT id FROM reviews WHERE application_id=%s AND status='pending'", (application['id'],))
        response = post(reviewers[0][1], f"reviews/{review['id']}/decision/", {'decision':'other_role','suggested_job_id':target['id']})
        assert response.status_code == 200, response.content
        if number < 3:
            assert post(admin[1], f"applications/{application['id']}/stage/", {'stage':'on_hold','reason':'Synthetic hold'}).status_code == 200
            assert post(admin[1], f"applications/{application['id']}/stage/", {'stage':'applied','reason':'Review again'}).status_code == 200
    history = reviewers[0][1].get(BASE + f"applications/{application['id']}/history/")
    assert history.status_code == 200
    assert history.json()['original_job_id'] == original
    assert len(history.json()['job_moves']) == 4
    assert history.json()['job_moves'][0]['from_job_id'] == original


def test_other_role_missing_invalid_or_existing_application(reviewers, submit, make_job):
    first, application = submit()
    second, _ = submit(email='applicant@example.test')
    review = fetch_one("SELECT id FROM reviews WHERE application_id=%s", (application['id'],))
    path = f"reviews/{review['id']}/decision/"
    assert post(reviewers[0][1], path, {'decision':'other_role'}).status_code == 400
    assert post(reviewers[0][1], path, {'decision':'shortlist','suggested_job_id':second['id']}).status_code == 400
    assert post(reviewers[0][1], path, {'decision':'other_role','suggested_job_id':first['id']}).status_code == 400
    assert post(reviewers[0][1], path, {'decision':'other_role','suggested_job_id':second['id']}).status_code == 409
    assert fetch_one('SELECT COUNT(*) AS n FROM application_job_moves')['n'] == 0
    assert fetch_one('SELECT status FROM reviews WHERE id=%s', (review['id'],))['status'] == 'pending'


def test_overdue_reminders_once_and_notifications_are_private(reviewers, submit, staff, admin):
    hr, hr_client = staff(role='hr')
    outsider, outsider_client = staff(role='employee', permissions=set())
    _, application = submit()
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


def test_no_late_reminder_after_decision_or_hold(reviewers, submit, admin):
    _, application = submit()
    execute("UPDATE reviews SET assigned_at=now()-interval '2 days',due_at=now()-interval '1 day'")
    assert post(admin[1], f"applications/{application['id']}/stage/", {'stage':'on_hold','reason':'Pause'}).status_code == 200
    call_command('remind_overdue_reviews', stdout=io.StringIO())
    assert fetch_one("SELECT COUNT(*) AS n FROM email_outbox WHERE dedupe_key LIKE '%%:late:%%'")['n'] == 0


def test_no_recipient_does_not_consume_the_only_reminder(reviewers,submit,admin):
    submit()
    execute("UPDATE reviews SET assigned_at=now()-interval '2 days',due_at=now()-interval '1 day'")
    execute('DELETE FROM user_permissions')
    call_command('remind_overdue_reviews',stdout=io.StringIO())
    assert fetch_one('SELECT reminded_at FROM reviews')['reminded_at'] is None
    execute("INSERT INTO user_permissions (user_id,permission_id,granted_by) SELECT %s,id,%s FROM permissions WHERE key='reviews.assign'",(admin[0].id,admin[0].id))
    call_command('remind_overdue_reviews',stdout=io.StringIO())
    assert fetch_one('SELECT reminded_at FROM reviews')['reminded_at'] is not None


def test_phase_four_permissions_and_csrf(staff, submit, admin):
    job, application = submit()
    _, client = staff(role='employee', permissions=set())
    assert client.get(BASE + 'settings/recruitment/').status_code == 403
    assert client.get(BASE + 'reviews/pool/', {'job_id':job['id']}).status_code == 403
    assert client.get(BASE + 'reviews/mine/').status_code == 403
    assert client.get(BASE + 'review-jobs/').status_code == 403
    assert client.get(BASE + f"applications/{application['id']}/history/").status_code == 404
    assert post(client, f"applications/{application['id']}/stage/", {'stage':'rejected','reason':'No'}).status_code == 403
    _, csrf_client = staff(role='super_admin', csrf=True)
    assert patch(csrf_client, 'settings/recruitment/', {'review_hours':12}).status_code == 403

from uuid import uuid4
import pytest
from apps.common.db.queries import execute, fetch_one

pytestmark = pytest.mark.django_db
BASE = '/api/v1/recruitment/'


def employee(user_id):
    return fetch_one("INSERT INTO employees (user_id,job_title,joined_on) VALUES (%s,'Engineer','2020-01-01') RETURNING id", (user_id,))['id']


def assign_review(application_id, employee_id, actor_id):
    return fetch_one("""INSERT INTO reviews (application_id,reviewer_id,assigned_by,due_at,batch_id)
        VALUES (%s,%s,%s,now()+interval '24 hours',%s) RETURNING id""",
        (application_id, employee_id, actor_id, uuid4()))['id']


def test_candidate_permissions_and_assignment_scope(staff, admin, submit):
    job, first = submit()
    _, second = submit(email='other@example.test')
    reviewer, client = staff(role='employee', permissions={'reviews.do'})
    reviewer_id = employee(reviewer.id)
    review_id = assign_review(first['id'], reviewer_id, admin[0].id)
    response = client.get(BASE + 'applications/')
    assert response.status_code == 200
    assert response.json()['total'] == 1
    assert response.json()['items'][0]['id'] == str(first['id'])
    assert client.get(f"{BASE}applications/{first['id']}/").status_code == 200
    assert client.get(f"{BASE}applications/{second['id']}/").status_code == 404
    resume = fetch_one('SELECT id FROM resumes WHERE application_id=%s', (second['id'],))
    assert client.get(f"{BASE}resumes/{resume['id']}/content/").status_code == 404
    assert client.get(BASE + 'applications/', {'search': 'other@'}).json()['total'] == 0
    execute("UPDATE reviews SET status='withdrawn' WHERE id=%s", (review_id,))
    assert client.get(BASE + 'applications/').json()['total'] == 0
    assert client.get(f"{BASE}applications/{first['id']}/").status_code == 404


def test_interviewer_scope_and_permission_revocation(staff, admin, submit):
    _, application = submit()
    actor, client = staff(role='employee', permissions={'interviews.take'})
    interviewer = employee(actor.id)
    interview = fetch_one("""INSERT INTO interviews (application_id,round,round_name,starts_at,ends_at,provider,scheduled_by)
        VALUES (%s,1,'Technical',now()+interval '1 day',now()+interval '25 hours','in_person',%s) RETURNING id""",
        (application['id'], admin[0].id))['id']
    execute('INSERT INTO interview_panel (interview_id,interviewer_id) VALUES (%s,%s)', (interview, interviewer))
    assert client.get(BASE + 'applications/').json()['total'] == 1
    resume = fetch_one('SELECT id FROM resumes')['id']
    response = client.get(f'{BASE}resumes/{resume}/content/')
    assert response.status_code == 200
    assert b''.join(response.streaming_content)
    execute("UPDATE interviews SET status='cancelled' WHERE id=%s", (interview,))
    assert client.get(BASE + 'applications/').json()['total'] == 0
    execute("UPDATE interviews SET status='scheduled' WHERE id=%s", (interview,))
    execute('DELETE FROM user_permissions WHERE user_id=%s', (actor.id,))
    assert client.get(f'{BASE}resumes/{resume}/content/').status_code == 403


@pytest.mark.parametrize('permissions', [set(), {'jobs.manage'}, {'reviews.assign'}, {'pay.view'}])
def test_unrelated_permissions_do_not_grant_candidate_access(staff, submit, permissions):
    _, application = submit()
    _, client = staff(role='hr', permissions=permissions)
    assert client.get(BASE + 'applications/').status_code == 403
    assert client.get(f"{BASE}applications/{application['id']}/").status_code == 403
    resume = fetch_one('SELECT id FROM resumes')['id']
    assert client.get(f'{BASE}resumes/{resume}/content/').status_code == 403


def test_admin_filters_pagination_and_no_pay(submit, admin):
    job, first = submit()
    _, second = submit(email='other@example.test', full_name='Second Synthetic')
    client = admin[1]
    response = client.get(BASE + 'applications/', {
        'department_id': job['department_id'], 'job_id': job['id'], 'step': 'applied',
        'channel': 'career_page', 'search': ' APPLICANT@example.test ', 'limit': 1,
    })
    assert response.status_code == 200
    assert response.json()['total'] == 1
    assert response.json()['items'][0]['id'] == str(first['id'])
    assert client.get(BASE + 'applications/', {'limit': 1, 'offset': 1}).json()['total'] == 2
    assert client.get(BASE + 'applications/', {'department_id': str(uuid4())}).json()['total'] == 0
    # Encrypted email matches only as a whole address; names still match partially.
    assert client.get(BASE + 'applications/', {'search': 'applicant@'}).json()['total'] == 0
    assert client.get(BASE + 'applications/', {'search': 'second syn'}).json()['total'] == 1
    assert client.get(BASE + 'applications/', {'search': "%' OR TRUE --"}).json()['total'] == 0
    assert client.get(BASE + 'applications/', {'step': 'accepted'}).json()['total'] == 0
    assert client.get(BASE + 'applications/', {'channel': 'linkedin'}).json()['total'] == 0
    assert client.get(BASE + 'applications/', {'limit': 101}).status_code == 422
    assert client.get(f'{BASE}applications/{uuid4()}/').status_code == 404
    assert client.get(f'{BASE}resumes/{uuid4()}/content/').status_code == 404
    assert 'current_pay' not in response.content.decode()
    assert 'expected_pay' not in response.content.decode()


def test_public_multipart_is_available_without_session_or_csrf(make_job, form, bot):
    from django.test import Client
    job = make_job()
    response = Client(enforce_csrf_checks=True).post(f"/api/v1/careers/jobs/{job['slug']}/apply/", form())
    assert response.status_code == 202, response.content


def test_word_download_is_always_attachment(submit, admin):
    from .test_intake import docx_file
    _, application = submit(resume=docx_file())
    resume = fetch_one('SELECT id FROM resumes')['id']
    response = admin[1].get(f'{BASE}resumes/{resume}/content/')
    assert response.status_code == 200 and response['Content-Disposition'].startswith('attachment;')
    assert b''.join(response.streaming_content)

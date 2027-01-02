from uuid import uuid4
import pytest
from django.db import transaction
from apps.common.db.queries import execute, fetch_one

pytestmark = pytest.mark.django_db
BASE = '/api/v1/recruitment/jobs/'


def test_job_channels_publication_and_counts(admin, make_job, client, submit):
    job = make_job(live=False)
    private = admin[1]
    assert client.get(BASE).status_code == 401
    assert client.get('/api/v1/careers/jobs/').json()['total'] == 0
    channels = private.get(f"{BASE}{job['id']}/channels/").json()
    assert len(channels) == 3
    assert len({row['tracking_code'] for row in channels}) == 3
    linkedin = next(row for row in channels if row['platform'] == 'linkedin')
    assert 'tracking_code=' in linkedin['application_path']
    response = private.patch(f"{BASE}{job['id']}/channels/linkedin/", data={
        'status': 'live', 'posting_url': 'https://www.linkedin.com/jobs/view/123'}, content_type='application/json')
    assert response.status_code == 200
    assert response.json()['posted_by'] == str(admin[0].id)
    assert response.json()['posted_at']
    public = f"/api/v1/careers/jobs/{job['slug']}/"
    assert client.get(public).status_code == 404
    detail = client.get(public, {'tracking_code': linkedin['tracking_code']})
    assert detail.status_code == 200
    assert set(detail.json()) == {'slug', 'title', 'description', 'description_html', 'location', 'department_name'}
    submit(job, tracking_code=linkedin['tracking_code'])
    assert private.get(f"{BASE}{job['id']}/").json()['candidate_count'] == 1
    assert private.get(BASE, {'search': 'Engineer', 'status': 'open', 'department_id': job['department_id']}).json()['total'] == 1
    assert private.get(BASE, {'search': "' OR 1=1 --"}).json()['total'] == 0


def test_channels_of_every_job_at_once(admin, make_job):
    first, second = make_job(), make_job(live=False)
    every = admin[1].get('/api/v1/recruitment/channels/').json()
    for job in (first, second):
        own = [{key: value for key, value in row.items() if key != 'job_id'} for row in every if row['job_id'] == job['id']]
        assert own == admin[1].get(f"{BASE}{job['id']}/channels/").json()
    assert len(every) == 6


def test_close_reopen_and_retired_department(admin, make_job, client):
    job = make_job()
    url = f"{BASE}{job['id']}/"
    public = f"/api/v1/careers/jobs/{job['slug']}/"
    closed = admin[1].patch(url, data={'status': 'closed'}, content_type='application/json')
    assert closed.status_code == 200 and closed.json()['closed_at']
    assert client.get(public).status_code == 404
    reopened = admin[1].patch(url, data={'status': 'open'}, content_type='application/json')
    assert reopened.status_code == 200 and reopened.json()['closed_at'] is None
    execute('UPDATE departments SET is_active=false WHERE id=%s', (job['department_id'],))
    assert client.get(public).status_code == 404
    assert admin[1].get(url).status_code == 200
    assert admin[1].patch(url, data={'status': 'open'}, content_type='application/json').status_code == 400
    assert admin[1].patch(url, data={'status': 'closed'}, content_type='application/json').status_code == 200


@pytest.mark.parametrize('permission', [[], ['candidates.manage'], ['reviews.do']])
def test_jobs_permission_is_explicit(staff, make_job, permission):
    job = make_job()
    _, client = staff(role='hr', permissions=permission)
    assert client.get(BASE).status_code == 403
    assert client.get(f"{BASE}{job['id']}/").status_code == 403
    assert client.get(f"{BASE}{job['id']}/channels/").status_code == 403
    assert client.get('/api/v1/recruitment/channels/').status_code == 403
    assert client.patch(f"{BASE}{job['id']}/", data={'title': 'Changed'}, content_type='application/json').status_code == 403
    assert client.patch(f"{BASE}{job['id']}/channels/indeed/", data={'status': 'live'}, content_type='application/json').status_code == 403


def test_create_validation_conflict_and_transaction(admin, department, monkeypatch):
    body = dict(slug='engineer', title='Engineer', department_id=str(department), location='Office', description='Build')
    client = admin[1]
    assert client.post(BASE, body, content_type='application/json').status_code == 201
    assert client.post(BASE, body, content_type='application/json').status_code == 409
    assert client.post(BASE, {**body, 'slug': 'bad slug'}, content_type='application/json').status_code == 422
    assert client.post(BASE, {**body, 'slug': 'new', 'created_by': str(admin[0].id)}, content_type='application/json').status_code == 422
    execute('UPDATE departments SET is_active=false WHERE id=%s', (department,))
    assert client.post(BASE, {**body, 'slug': 'retired'}, content_type='application/json').status_code == 400
    execute('UPDATE departments SET is_active=true WHERE id=%s', (department,))
    def fail(*args, **kwargs):
        raise RuntimeError('synthetic audit outage')
    monkeypatch.setattr('apps.recruitment.services.jobs.audit', fail)
    with pytest.raises(RuntimeError):
        client.post(BASE, {**body, 'slug': 'rolled-back'}, content_type='application/json')
    assert fetch_one("SELECT COUNT(*) AS n FROM jobs WHERE slug='rolled-back'")['n'] == 0


@pytest.mark.parametrize('body,status', [({'title': None}, 400), ({'status': 'invalid'}, 422),
    ({'department_id': None}, 400), ({'slug': 'changed'}, 422), ({'hiring_manager_id': str(uuid4())}, 400)])
def test_job_patch_validation(admin, make_job, body, status):
    job = make_job()
    assert admin[1].patch(f"{BASE}{job['id']}/", body, content_type='application/json').status_code == status


@pytest.mark.parametrize('body,status', [({'posting_url': 'javascript:alert(1)'}, 400),
    ({'posting_url': 'https://u:p@example.test'}, 400), ({'status': None}, 400), ({'status': 'bad'}, 422)])
def test_channel_validation(admin, make_job, body, status):
    job = make_job()
    assert admin[1].patch(f"{BASE}{job['id']}/channels/linkedin/", body, content_type='application/json').status_code == status


def test_draft_cannot_be_published_and_missing_ids(admin, make_job):
    job = make_job(status='draft', live=False)
    client = admin[1]
    assert client.patch(f"{BASE}{job['id']}/channels/career_page/", {'status': 'live'}, content_type='application/json').status_code == 400
    assert client.get(f'{BASE}{uuid4()}/').status_code == 404
    assert client.get(f'{BASE}{uuid4()}/channels/').status_code == 404
    assert client.get(BASE, {'limit': 101}).status_code == 422
    assert client.get(BASE, {'offset': -1}).status_code == 422


def test_mutations_require_csrf(staff, make_job):
    job = make_job()
    _, client = staff(csrf=True)
    assert client.patch(f"{BASE}{job['id']}/", {'title': 'Changed'}, content_type='application/json').status_code == 403
    csrf = client.get('/accounts/csrf/').json()['csrfToken']
    assert client.patch(f"{BASE}{job['id']}/", {'title': 'Changed'}, content_type='application/json', HTTP_X_CSRFTOKEN=csrf).status_code == 200


def test_visitors_get_formatting_as_html_or_none_at_all(admin, make_job, client):
    text = 'We need **someone** <u>good</u>.\n\n- One\n  - Inside<br>same point\n- Two <script>alert(1)</script>'
    job = make_job()
    url = f"{BASE}{job['id']}/"
    assert admin[1].patch(url, data={'description': text}, content_type='application/json').status_code == 200
    assert admin[1].get(url).json()['description'] == text  # The editor gets what was written.
    for shown in (client.get(f"/api/v1/careers/jobs/{job['slug']}/").json(), client.get('/api/v1/careers/jobs/').json()['items'][0]):
        assert shown['description'] == 'We need someone good.\n\n• One\n    • Inside\n      same point\n• Two <script>alert(1)</script>'
        assert '<strong>someone</strong> <u>good</u>' in shown['description_html'] and '<script' not in shown['description_html']

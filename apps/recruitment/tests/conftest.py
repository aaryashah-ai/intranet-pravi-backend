import io
from uuid import uuid4
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from pypdf import PdfWriter
from apps.common import permissions as P
from apps.common.authentication import AuthenticatedUser
from apps.common.db.queries import fetch_all, fetch_one
from apps.common.security.fields import CANDIDATES
from apps.common.tests.test_authentication import create_user, login_session


@pytest.fixture(autouse=True)
def intake_settings(settings):
    settings.GOOGLE_ALLOWED_DOMAINS = ('example.test',)
    settings.TURNSTILE_SECRET_KEY = 'fake-test-secret'
    settings.TURNSTILE_ALLOWED_HOSTNAMES = ('localhost',)
    settings.RECRUITMENT_CONSENT_VERSION = 'test-v1'
    settings.RECRUITMENT_CONSENT_TEXT = 'Synthetic test notice: retention three years.'
    settings.RECRUITMENT_INTAKE_PER_MINUTE = 100


@pytest.fixture
def staff():
    def make(role='super_admin', permissions=None, csrf=False):
        if permissions is None:
            permissions = {row['key'] for row in fetch_all('SELECT key FROM permissions WHERE default_roles ? %s', (role,))}
        user_id = create_user(role=role, permissions=permissions)
        client = Client(enforce_csrf_checks=csrf)
        login_session(client, user_id)
        return AuthenticatedUser(user_id, f'{user_id}@example.test', 'Test', role, frozenset(P.expand(permissions))), client
    return make


@pytest.fixture
def admin(staff):
    return staff()


@pytest.fixture
def department():
    return fetch_one("INSERT INTO departments (name) VALUES ('Engineering') RETURNING id")['id']


@pytest.fixture
def manager(staff):
    """The hiring manager of every test job."""
    actor, client = staff(role='employee', permissions={'reviews.do'})
    employee_id = fetch_one("INSERT INTO employees (user_id,job_title,joined_on) VALUES (%s,'Manager','2020-01-01') RETURNING id", (actor.id,))['id']
    return actor, client, employee_id


@pytest.fixture
def make_job(admin, department, manager):
    def make(status='open', live=True, **values):
        client = admin[1]
        response = client.post('/api/v1/recruitment/jobs/', data={
            'slug': 'engineer-' + uuid4().hex[:10], 'title': 'Engineer', 'department_id': str(department),
            'location': 'Ahmedabad', 'description': 'Build software', 'status': status,
            'hiring_manager_id': str(manager[2]), **values,
        }, content_type='application/json')
        assert response.status_code == 201, response.content
        job = response.json()
        if live:
            response = client.patch(f"/api/v1/recruitment/jobs/{job['id']}/channels/career_page/",
                                    data={'status': 'live'}, content_type='application/json')
            assert response.status_code == 200, response.content
        return job
    return make


@pytest.fixture
def pdf():
    def make(name='resume.pdf'):
        stream = io.BytesIO()
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        writer.write(stream)
        return SimpleUploadedFile(name, stream.getvalue(), content_type='application/pdf')
    return make


@pytest.fixture
def bot(monkeypatch):
    monkeypatch.setattr('apps.recruitment.services.protection.verify_bot', lambda token: None)


@pytest.fixture
def form(pdf):
    def make(**changes):
        values = dict(full_name='Synthetic Applicant', email='applicant@example.test', phone='1234567890',
            city='Ahmedabad', experience_years='2.5', notice_period_days='30', class_10='80%', class_12='85%',
            degree='B.Tech', consent='true', consent_version='test-v1', bot_token=uuid4().hex, resume=pdf())
        return {**values, **changes}
    return make


@pytest.fixture
def submit(client, make_job, form, bot):
    def make(job=None, **changes):
        job = job or make_job()
        response = client.post(f"/api/v1/careers/jobs/{job['slug']}/apply/", form(**changes))
        assert response.status_code == 202, response.content
        row = fetch_one('SELECT a.* FROM applications a JOIN candidates c ON c.id=a.candidate_id WHERE a.job_id=%s AND c.email_hmac=%s',
                        (job['id'], CANDIDATES.lookup('email', changes.get('email', 'applicant@example.test'))))
        return job, row
    return make

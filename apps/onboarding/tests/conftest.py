import io
import json
from datetime import timedelta
from uuid import uuid4

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from pypdf import PdfWriter

from apps.common import permissions as P
from apps.common.authentication import AuthenticatedUser
from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.security.fields import CANDIDATES
from apps.common.tests.test_authentication import create_user, login_session
from apps.onboarding.integrations import google_directory, storage
from apps.people.services.common import today

HR = '/api/v1/onboarding/'
WELCOME = '/api/v1/welcome/'
FORMS = '/api/v1/my-onboarding/'
DETAILS = {'name': 'Ananya Rao', 'date_of_birth': '1996-01-28', 'phone': '+91 98765 43210', 'address': '7 Lake View Road',
           'emergency_contact_name': 'Kiran Rao', 'emergency_contact_relation': 'Father', 'emergency_contact_phone': '+91 98765 00000',
           'blood_group': 'O+'}


@pytest.fixture(autouse=True)
def company(settings):
    settings.GOOGLE_ALLOWED_DOMAINS = ('example.test',)


@pytest.fixture
def staff():
    def make(role='hr', permissions=None):
        if permissions is None:
            permissions = {row['key'] for row in fetch_all('SELECT key FROM permissions WHERE default_roles ? %s', (role,))}
        user_id = create_user(role=role, permissions=permissions)
        client = Client()
        login_session(client, user_id)
        return AuthenticatedUser(user_id, f'{user_id}@example.test', 'Test', role, frozenset(P.expand(permissions))), client
    return make


@pytest.fixture
def hr(staff):
    return staff()


def send(client, method, path, data=None, **headers):
    return getattr(client, method)(path, data=json.dumps(data or {}), content_type='application/json', headers=headers)


@pytest.fixture
def boss(staff):
    actor, _ = staff(role='employee', permissions=set())
    return fetch_one("INSERT INTO employees (user_id,job_title,joined_on) VALUES (%s,'Lead','2020-01-01') RETURNING id", (actor.id,))['id']


@pytest.fixture
def offered(hr, boss):
    """An application that waits for the answer to the offer."""
    def make(name='Ananya Rao', email='ananya@mail.example', step='offer_sent'):
        department = fetch_one("INSERT INTO departments (name) VALUES (%s) RETURNING id", (uuid4().hex,))['id']
        job = fetch_one("""INSERT INTO jobs (slug,title,department_id,location,description,status,hiring_manager_id,hr_owner_id,created_by)
            VALUES (%s,'Analyst',%s,'Ahmedabad','x','draft',%s,%s,%s) RETURNING id""", (uuid4().hex, department, boss, hr[0].id, hr[0].id))['id']
        candidate = uuid4()
        sealed = CANDIDATES.seal(candidate, {'email': email, 'phone': '+91 90000 00000'})
        execute(f"INSERT INTO candidates (id,full_name,delete_after,{','.join(sealed)}) VALUES (%s,%s,current_date+900,%s,%s,%s)", (candidate, name, *sealed.values()))
        return fetch_one("""INSERT INTO applications (candidate_id,job_id,channel,step) VALUES (%s,%s,'email',%s) RETURNING id""",
                         (candidate, job, step))['id']
    return make


def forms_of(client, *names):
    """The templates with these names, or the ones that are chosen by themselves."""
    return [{'id': form['id']} for form in client.get(HR + 'forms/').json() if (form['name'] in names if names else form['is_default'])]


ALL_FORMS = ('Personal details', 'Documents', 'Previous employment')


@pytest.fixture
def begin(hr, offered, boss):
    """HR presses Start onboarding on somebody who accepted. Returns the application and the answer."""
    def make(client=None, name='Ananya Rao', email='ananya@mail.example', application=None, names=(), **values):
        application = application or offered(name=name, email=email, step='accepted')
        response = send(client or hr[1], 'post', HR, {
            'application_id': str(application), 'company_name': '.'.join(name.lower().split()), 'forms': forms_of(hr[1], *names),
            'manager_id': str(boss),
            'joining_on': (today() + timedelta(days=30)).isoformat(), **values})
        assert response.status_code == 200, response.content
        return application, response.json()
    return make


def pdf(name='scan.pdf'):
    stream, writer = io.BytesIO(), PdfWriter()
    writer.add_blank_page(width=100, height=100)
    writer.write(stream)
    return SimpleUploadedFile(name, stream.getvalue(), content_type='application/pdf')


class Welcome:
    """The browser of somebody who opened the link in the first email."""

    def __init__(self, key):
        self.client, self.link = Client(), key

    def open(self):
        return send(self.client, 'post', WELCOME, {'key': self.link})

    def password(self):
        return send(self.client, 'post', WELCOME + 'password/', {'key': self.link})


class Joiner:
    """The browser of a new joiner who signed in with the company account."""

    def __init__(self, onboarding_id):
        user = fetch_one('SELECT id,email FROM users WHERE onboarding_id=%s', (onboarding_id,))
        self.id, self.client = user['id'], Client()
        execute("""INSERT INTO google_identities (user_id,subject,hosted_domain) VALUES (%s,%s,'example.test')
            ON CONFLICT DO NOTHING""", (self.id, str(self.id)))
        session = self.client.session
        session.update({'user_id': str(self.id), 'google_subject': str(self.id), 'authenticated_email': user['email']})
        session.save()

    def forms(self):
        response = self.client.get(FORMS)
        assert response.status_code == 200, response.content
        return response.json()

    def answer(self, row, **data):
        return send(self.client, 'patch', f"{FORMS}answers/{row['id']}/", data)

    def upload(self, row, file=None):
        return self.client.post(f"{FORMS}answers/{row['id']}/files/", {'file': file or pdf()})

    def fill(self):
        for row in self.forms()['answers']:
            if row['kind'] == 'file' and row['is_required'] and not row['files']:
                assert self.upload(row).status_code == 200
        self.fill_details()

    def fill_details(self):
        for row in self.forms()['answers']:
            if row['fills'] in DETAILS:
                assert self.answer(row, value=DETAILS[row['fills']]).status_code == 200

    def submit(self):
        return send(self.client, 'post', FORMS + 'submit/', {'notice_version': self.forms()['notice']['version'], 'agree': True})


def welcome_page(client, onboarding_id):
    """Practice mode: open the page behind the first email."""
    path = send(client, 'post', f'{HR}{onboarding_id}/practice-link/').json()['path']
    page = Welcome(path.split('#')[1])
    assert page.open().status_code == 200
    return page


def verify(client, onboarding_id, **changes):
    page = client.get(f'{HR}{onboarding_id}/').json()
    ids = [row['id'] for row in page['answers']]
    assert send(client, 'post', f'{HR}{onboarding_id}/check/', {'answer_ids': ids, 'state': 'ok'}).status_code == 200
    return send(client, 'post', f'{HR}{onboarding_id}/verify/', changes)


@pytest.fixture
def live(settings, monkeypatch):
    """Production, with an imitation of Google and S3."""
    settings.ONBOARDING_MODE = 'live'
    settings.SITE_URL = 'https://intranet.example.test'
    settings.GOOGLE_WORKSPACE_DOMAIN, settings.GOOGLE_WORKSPACE_UNIT = 'example.test', '/New joiners'
    settings.ONBOARDING_NOTICE_VERSION, settings.ONBOARDING_NOTICE_TEXT = 'v1', 'Notice'

    class World:
        files, users, calls, fail = {}, {}, [], None
    world = World()
    world.files, world.users, world.calls = {}, {}, []

    def ask(operation, cleanup=False, **values):
        world.calls.append((operation, cleanup))
        if operation == 'put_object':
            world.files[values['Key']] = values['Body']
        elif operation == 'get_object':
            return {'Body': io.BytesIO(world.files[values['Key']])}
        elif operation == 'delete_object':
            del world.files[values['Key']]
        elif operation == 'list_objects_v2':
            from datetime import UTC, datetime
            return {'Contents': [{'Key': key, 'LastModified': datetime(2020, 1, 1, tzinfo=UTC)} for key in world.files]}

    class Answer:
        def __init__(self, status, data):
            self.status_code, self.data = status, data

        def json(self):
            return self.data

    def call(provider, method, url, *, allow=(), headers=None, json=None):
        world.calls.append((method, url))
        if world.fail:
            raise world.fail
        if method == 'GET':
            user = world.users.get(url.rsplit('/', 1)[-1].replace('%40', '@'))
            return Answer(200, user) if user else Answer(404, {})
        if method == 'PUT':
            user = next(row for row in world.users.values() if row['id'] == url.rsplit('/', 1)[-1])
            user.update(json)
            return Answer(200, user)
        if json['primaryEmail'] in world.users:
            return Answer(409, {'error': {'message': 'Entity already exists.'}})
        world.users[json['primaryEmail']] = {'id': f'g{len(world.users)}', **json}
        return Answer(200, world.users[json['primaryEmail']])
    monkeypatch.setattr(storage, 'ask', ask)
    monkeypatch.setattr(google_directory, 'call', call)
    monkeypatch.setattr(google_directory, 'headers', lambda: {})
    return world

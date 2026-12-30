import os
import subprocess
import sys
from io import StringIO

import pytest
from django.core.management import CommandError, call_command
from django.test import Client

from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.tests.test_account_services import insert_target

CODE = 'synthetic-staging-code-for-tests'
URL = '/accounts/staging/login/'
pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def staging(settings):
    settings.STAGING_LOGIN_CODE = CODE
    settings.GOOGLE_ALLOWED_DOMAINS = ('example.test',)


@pytest.fixture
def account():
    return insert_target()


def sign_in(client, account, code=CODE):
    return client.post(URL, {'email': f' {account}@EXAMPLE.test ', 'code': code})


def test_added_user_signs_in_without_linking_a_google_account(client, account):
    old_key = client.session.session_key
    response = sign_in(client, account)
    assert (response.status_code, response['Location']) == (302, '/')
    assert client.session.session_key != old_key
    assert client.get('/api/v1/me/').json()['id'] == str(account)
    assert fetch_one('SELECT COUNT(*) AS n FROM google_identities')['n'] == 0
    assert [row['action'] for row in fetch_all('SELECT action FROM audit_events')] == ['session.login']


@pytest.mark.parametrize('code', ['', 'wrong', CODE[:-1], 'पासवर्ड'])
def test_wrong_code_is_refused(client, account, code):
    assert sign_in(client, account, code).status_code == 403
    assert client.get('/api/v1/me/').status_code == 401


def test_unknown_and_inactive_users_are_refused(client, account):
    assert client.post(URL, {'email': 'nobody@example.test', 'code': CODE}).status_code == 403
    execute('UPDATE users SET is_active = FALSE WHERE id = %s', (account,))
    assert sign_in(client, account).status_code == 403


def test_changing_or_removing_the_code_ends_its_sessions(client, account, settings):
    sign_in(client, account)
    settings.STAGING_LOGIN_CODE = 'a-different-synthetic-code'
    assert client.get('/api/v1/me/').status_code == 401
    sign_in(client, account, settings.STAGING_LOGIN_CODE)
    assert client.get('/api/v1/me/').status_code == 200
    settings.STAGING_LOGIN_CODE = ''
    assert client.get('/api/v1/me/').status_code == 401


def test_page_does_not_exist_when_no_code_is_set(client, account, settings):
    settings.STAGING_LOGIN_CODE = ''
    assert client.get(URL).status_code == 404
    assert sign_in(client, account, '').status_code == 404


def test_form_requires_its_csrf_token(account):
    client = Client(enforce_csrf_checks=True)
    assert sign_in(client, account).status_code == 403
    page = client.get(URL)
    token = page.context['csrf_token']
    response = client.post(URL, {'email': f'{account}@example.test', 'code': CODE, 'csrfmiddlewaretoken': str(token)})
    assert response.status_code == 302


@pytest.mark.parametrize('module, code, expected', [
    ('production', CODE, "''"), ('staging', CODE, repr(CODE)), ('staging', '', "''"), ('staging', 'short', None),
])
def test_only_staging_settings_accept_the_code(module, code, expected):
    from apps.common.security.tests.test_crypto import PRODUCTION
    environment = {**os.environ, **PRODUCTION, 'DJANGO_SETTINGS_MODULE': f'config.settings.{module}',
                   'STAGING_LOGIN_CODE': code}
    result = subprocess.run([sys.executable, '-c', 'from django.conf import settings as s; print(repr(s.STAGING_LOGIN_CODE))'],
                            env=environment, capture_output=True, text=True, timeout=60)
    if expected is None:
        assert 'STAGING_LOGIN_CODE must have' in result.stderr
    else:
        assert result.stdout.strip() == expected, result.stderr


def test_main_page_opens_the_choice_of_demo_people_and_allows_switching(client, account, settings):
    call_command('bootstrap_super_admin', email='owner@example.test', name='Owner', stdout=StringIO())
    call_command('seed_demo', stdout=StringIO())
    roles = [row['role'] for row in fetch_all("SELECT role FROM users WHERE email LIKE 'demo.%%'", ())]
    assert (roles.count('admin'), roles.count('hr'), roles.count('employee'), len(roles)) == (2, 1, 7, 10)
    steps = {row['step'] for row in fetch_all('SELECT step FROM applications')}
    assert steps == {'applied', 'shortlist_pending', 'screening_pending', 'screened', 'schedule_pending',
                     'scheduled', 'rejected'}
    assert {row['status'] for row in fetch_all('SELECT status FROM leave_requests')} == {
        'pending', 'approved', 'rejected', 'cancelled'}

    page = client.get('/', follow=True)
    assert 'demo.hr1@example.test' in page.content.decode()
    assert 'owner@example.test' not in page.content.decode()
    client.post(URL, {'email': 'demo.hr1@example.test', 'code': CODE})
    assert client.get('/api/v1/me/').json()['role'] == 'hr'
    client.post(URL, {'email': 'demo.employee1@example.test'})
    assert client.get('/api/v1/me/').json()['name'] == 'Ananya Das'
    assert client.get('/api/v1/hrms/leave/balance').status_code == 200

    again = StringIO()
    call_command('seed_demo', stdout=again)
    assert 'already there' in again.getvalue()

    # Earlier leave can be added to the same people later, once.
    before = fetch_all('SELECT employee_id, SUM(days) AS balance FROM leave_entries GROUP BY 1 ORDER BY 1')
    assert all(row['balance'] >= 0 for row in before)
    again = StringIO()
    call_command('seed_demo', '--history', stdout=again)
    assert 'Added 0 earlier' in again.getvalue()
    assert fetch_all('SELECT employee_id, SUM(days) AS balance FROM leave_entries GROUP BY 1 ORDER BY 1') == before


def test_demo_super_admin_is_listed_and_leads_the_company(client, account, settings):
    call_command('bootstrap_super_admin', email='demo.owner@example.test', name='Aditi Sharma', stdout=StringIO())
    call_command('seed_demo', stdout=StringIO())
    reports = fetch_all("""SELECT u.name FROM employees e JOIN users u ON u.id = e.user_id
        JOIN employees m ON m.id = e.manager_id JOIN users b ON b.id = m.user_id WHERE b.name = 'Aditi Sharma'""", ())
    assert {row['name'] for row in reports} == {'Rohan Mehta', 'Neha Kapoor'}
    assert 'demo.owner@example.test' in client.get('/', follow=True).content.decode()


def test_demo_data_is_refused_outside_staging(settings):
    settings.STAGING_LOGIN_CODE, settings.DEBUG = '', False
    with pytest.raises(CommandError, match='staging or local'):
        call_command('seed_demo')

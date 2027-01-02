"""Production, against an imitation of Google and S3."""
import base64
import json
from datetime import timedelta
from uuid import uuid4

import pytest

from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.queries import messaging
from apps.common.services.delivery import send_email
from apps.onboarding.configuration import validate_onboarding
from apps.onboarding.integrations import google_directory
from apps.onboarding.services import upkeep
from apps.onboarding.services.accounts import close_due, create_due
from apps.people.services.common import today
from apps.recruitment.integrations.http import ProviderError
from .conftest import HR, Joiner, Welcome, send, verify

pytestmark = pytest.mark.django_db
ADDRESS = 'ananya.rao@example.test'


def mail(kind, mailoutbox, settings):
    """Send the newest queued email of this kind and return it."""
    settings.EMAIL_FROM = 'Pravi <hello@example.test>'
    execute("UPDATE email_outbox SET next_attempt_at=now()-interval '1 minute'")
    execute("UPDATE email_outbox SET status='failed' WHERE status='queued' AND data->>'email' IS DISTINCT FROM %s", (kind,))
    message = messaging.claim('email')
    send_email(message)
    messaging.finish(message, 'sent')
    return mailoutbox[-1]


@pytest.fixture
def started(live, begin):
    """Start onboarding was pressed, so that the job can make the account."""
    def make(**values):
        application, answer = begin(**values)
        assert answer['would'] == [] and answer['joiner']['status'] == 'creating' and live.users == {}
        return application, answer['joiner']['id']
    return make


@pytest.fixture
def sent(started):
    def make(**values):
        application, onboarding_id = started(**values)
        assert create_due() == (1, 0)
        joiner = Joiner(onboarding_id)
        joiner.fill()
        assert joiner.submit().status_code == 200
        return application, onboarding_id, joiner
    return make


def state(onboarding_id):
    execute("UPDATE onboardings SET next_attempt_at=now()-interval '1 minute',lease_until=NULL WHERE status='creating'")
    return fetch_one('SELECT * FROM onboardings WHERE id=%s', (onboarding_id,))


def did_not_join(client, application):
    response = send(client, 'post', f'/api/v1/recruitment/applications/{application}/joining/', {'request_id': str(uuid4()), 'result': 'did_not_join'})
    assert response.status_code == 200, response.content


# ---------- from the button to the intranet ----------
def test_the_account_comes_first_and_the_email_says_how_to_sign_in(started, live, mailoutbox, settings):
    _, onboarding_id = started()
    assert create_due() == (1, 0) and create_due() == (0, 0)
    account = live.users[ADDRESS]
    assert account['orgUnitPath'] == '/New joiners' and account['changePasswordAtNextLogin'] and account['name'] == {'givenName': 'Ananya', 'familyName': 'Rao'}
    row = state(onboarding_id)
    assert row['status'] == 'sent' and row['google_id'] == account['id'] and row['employee_id'] is None
    text = mail('form', mailoutbox, settings).body
    assert ADDRESS in text and 'https://intranet.example.test/\n' in text + '\n' and account['password'] not in text
    page = Welcome(text.split('/welcome#')[1].split()[0])
    assert page.open().json()['company_email'] == ADDRESS
    assert page.password().json() == {'password': account['password']} and page.password().json() == {'password': None}
    # The password and the link are in no queue or audit event.
    everything = json.dumps([fetch_all(f'SELECT * FROM {table}') for table in ('email_outbox', 'audit_events', 'notifications')], default=str)
    assert not any(secret in everything for secret in (account['password'], '/welcome#'))


def test_verifying_makes_the_employee_record_from_the_answers(sent, hr, mailoutbox, settings, boss):
    application, onboarding_id, joiner = sent()
    response = verify(hr[1], onboarding_id)
    assert response.status_code == 200 and response.json()['would'] == [], response.content
    row = state(onboarding_id)
    assert row['status'] == 'done'
    profile = hr[1].get(f"/api/v1/people/employees/{row['employee_id']}/").json()
    assert (profile['name'], profile['personal_email'], profile['date_of_birth'], profile['blood_group'], profile['manager_id']) == (
        'Ananya Rao', 'ananya@mail.example', '1996-01-28', 'O+', str(boss))
    assert fetch_one('SELECT application_id FROM employees WHERE id=%s', (row['employee_id'],))['application_id'] == application
    assert 'everything is verified' in mail('ready', mailoutbox, settings).body
    assert joiner.client.get('/api/v1/me/').json()['is_joining'] is False


# ---------- Google ----------
def test_a_break_after_google_answers_makes_no_second_account(started, live, monkeypatch):
    _, onboarding_id = started()
    real = google_directory.call

    def lost(*args, **kwargs):
        real(*args, **kwargs)
        raise ProviderError('google_unavailable')
    monkeypatch.setattr(google_directory, 'call', lost)
    assert create_due() == (0, 0)
    password = live.users[ADDRESS]['password']
    monkeypatch.setattr(google_directory, 'call', real)
    state(onboarding_id)
    assert create_due() == (1, 0) and len(live.users) == 1 and live.users[ADDRESS]['password'] == password


def test_somebody_elses_address_is_never_taken(started, live, hr):
    _, onboarding_id = started()
    live.users[ADDRESS] = {'id': 'other'}
    assert create_due() == (0, 1)
    row = state(onboarding_id)
    assert (row['status'], row['problem']) == ('needs_help', 'google_address_taken')
    assert fetch_one('SELECT COUNT(*) AS n FROM users WHERE email=%s', (ADDRESS,))['n'] == 0
    assert send(hr[1], 'post', f'{HR}{onboarding_id}/try-again/', {'company_name': 'ananya.r'}).status_code == 200
    state(onboarding_id)
    assert create_due() == (1, 0) and 'ananya.r@example.test' in live.users


def test_a_suggested_address_is_free_in_google_too(live, hr):
    live.users[ADDRESS] = {'id': 'other'}
    name, domain = ADDRESS.split('@')
    full_name = ' '.join(part.capitalize() for part in name.split('.'))
    suggested = hr[1].get(f'{HR}address/', {'full_name': full_name}).json()
    assert suggested['email'] == f'{name}2@{domain}'


def test_without_a_google_account_only_the_login_is_made(started, live, mailoutbox, settings):
    _, onboarding_id = started(create_google=False)
    assert create_due() == (1, 0) and live.users == {} and state(onboarding_id)['status'] == 'sent'
    assert 'gives you your first password' in mail('form', mailoutbox, settings).body


def test_google_is_asked_six_times_and_then_hr(started, live):
    _, onboarding_id = started()
    live.fail = ProviderError('google_unavailable')
    for _ in range(5):
        assert create_due() == (0, 0)
        assert state(onboarding_id)['status'] == 'creating'
    assert create_due() == (0, 1)


def test_no_licence_is_not_tried_again(started, live, monkeypatch):
    _, onboarding_id = started()

    class Full:
        status_code = 412

        def json(self):
            return {'error': {'message': 'Domain user limit reached.'}}
    monkeypatch.setattr(google_directory, 'call', lambda *args, **kwargs: Full())
    assert create_due() == (0, 1) and state(onboarding_id)['problem'] == 'google_no_licence'


def test_not_more_than_the_daily_number_of_accounts(started, live, settings):
    _, onboarding_id = started()
    settings.ONBOARDING_ACCOUNTS_PER_DAY = 0
    assert create_due() == (0, 0) and live.users == {}
    assert state(onboarding_id)['problem'] == 'daily_limit'


def test_sending_again_gives_a_new_password_only_when_the_first_was_seen_and_not_used(started, live, hr):
    _, onboarding_id = started()
    create_due()
    first = live.users[ADDRESS]['password']
    again = lambda: send(hr[1], 'post', f'{HR}{onboarding_id}/send/').status_code  # noqa: E731
    assert again() == 200 and live.users[ADDRESS]['password'] == first
    execute('UPDATE onboardings SET first_password_enc=NULL')
    assert again() == 200 and live.users[ADDRESS]['password'] != first
    second = live.users[ADDRESS]['password']
    Joiner(onboarding_id)
    execute('UPDATE onboardings SET first_password_enc=NULL')
    assert again() == 200 and live.users[ADDRESS]['password'] == second


# ---------- did not join ----------
def test_did_not_join_closes_both_accounts_and_later_deletes_the_documents(sent, live, hr):
    application, onboarding_id, joiner = sent()
    did_not_join(hr[1], application)
    assert joiner.client.get('/api/v1/me/').status_code == 401
    assert close_due() == 1 and live.users[ADDRESS]['suspended'] and close_due() == 0
    execute("UPDATE onboardings SET stopped_at=now()-interval '31 days'")
    people, deleted = upkeep.clean_up()
    assert people == 1 and deleted > 0 and live.files == {}


def test_the_first_email_is_not_sent_after_did_not_join(started, hr):
    application, _ = started()
    create_due()
    did_not_join(hr[1], application)
    execute("UPDATE email_outbox SET next_attempt_at=now()-interval '1 minute'")
    with pytest.raises(ProviderError, match='onboarding_moved_on'):
        send_email(messaging.claim('email'))


# ---------- files and reminders ----------
def test_files_without_a_record_are_deleted_with_the_second_key(live):
    live.files['onboarding/lost'] = b'x'
    assert upkeep.clean_up() == (0, 1) and live.files == {}
    assert ('delete_object', True) in live.calls and ('list_objects_v2', True) in live.calls


def test_files_leave_the_server_encrypted(sent, live):
    sent()
    assert live.files and not any(b'%PDF' in content for content in live.files.values())
    assert fetch_one('SELECT COUNT(*) AS n FROM stored_files')['n'] == 0


def test_reminders_once_a_day_and_five_at_most(started):
    started()
    create_due()
    execute('UPDATE onboardings SET due_on=%s', (today(),))
    assert upkeep.remind() == 1 and upkeep.remind() == 0
    execute("UPDATE onboardings SET reminded_on=current_date-9,due_on=%s,reminders=5", (today() - timedelta(days=3),))
    assert upkeep.remind() == 0


# ---------- the switch ----------
def test_live_mode_does_not_start_with_something_missing():
    key = base64.b64encode(json.dumps({'client_email': 'a', 'private_key': 'b', 'token_uri': 'c'}).encode()).decode()
    good = {name: 'x' for name in ('DOCUMENTS_BUCKET', 'DOCUMENTS_KEY_ID', 'DOCUMENTS_KEY_SECRET', 'DOCUMENTS_CLEANUP_KEY_SECRET',
                                   'ONBOARDING_NOTICE_VERSION', 'ONBOARDING_NOTICE_TEXT', 'SMTP_HOST', 'EMAIL_FROM')}
    good.update(GOOGLE_WORKSPACE_KEY=key, GOOGLE_WORKSPACE_DOMAIN='example.test', GOOGLE_ALLOWED_DOMAINS=('example.test',),
                GOOGLE_WORKSPACE_UNIT='/New joiners', DOCUMENTS_CLEANUP_KEY_ID='y', SITE_URL='https://intranet.example.test')
    validate_onboarding(good)
    for change in ({'GOOGLE_WORKSPACE_KEY': ''}, {'GOOGLE_WORKSPACE_KEY': 'nonsense'}, {'GOOGLE_WORKSPACE_UNIT': '/'}, {'DOCUMENTS_BUCKET': ''},
                   {'GOOGLE_WORKSPACE_DOMAIN': 'other.test'}, {'DOCUMENTS_CLEANUP_KEY_ID': 'x'}, {'SITE_URL': 'http://x.test'}):
        with pytest.raises(RuntimeError):
            validate_onboarding({**good, **change})


def test_google_is_locked_a_second_time_behind_the_switch(settings):
    settings.ONBOARDING_MODE = 'practice'
    with pytest.raises(RuntimeError, match='live mode'):
        google_directory.create(email='a@example.test', first_name='A', last_name='B', password='x', reference='1')

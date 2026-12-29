"""Calendar, Meet and Zoom delivery against stateful fake providers; no network access."""
import io
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen
from urllib.error import HTTPError
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from uuid import UUID

import pytest
import requests
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.utils import timezone

from apps.common.db.management.commands import authorize_interview_calendar as authorize
from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.recruitment.queries import interview_sync as q
from apps.recruitment.services.interview_sync import MAX_ATTEMPTS, sync_pending
from .test_interviews import BASE, booking, finish, post, schedule, setup_interviews  # noqa: F401

pytestmark = pytest.mark.django_db


class Reply:
    def __init__(self, status=200, data=None):
        self.status_code, self.data = status, data

    def json(self):
        if self.data is None:
            raise ValueError('no body')
        return self.data


class Providers:
    """Behaves like the used parts of both APIs and records every guest notification."""

    def __init__(self):
        self.events, self.meetings, self.calls, self.emails = {}, {}, [], []
        self.fail, self.meet_pending, self.before = {}, False, None

    def request(self, method, url, *, timeout, params=None, json=None, headers=None, **kwargs):
        name = 'token' if 'oauth' in url or 'oauth2' in url else 'google' if 'googleapis' in url else 'zoom'
        self.calls.append((name, method))
        if self.before:
            hook, self.before = self.before, None
            hook()
        failure = self.fail.get((name, method))
        if isinstance(failure, Exception):
            raise failure
        if failure:
            return Reply(failure, {'error': 'applicant@example.test secret'})
        if name == 'token':
            return Reply(200, {'access_token': 'fake'})
        assert headers == {'Authorization': 'Bearer fake'}
        return getattr(self, name)(method, urlsplit(url).path.rsplit('/', 1)[-1], params or {}, json)

    def google(self, method, key, params, data):
        if method == 'POST':
            if data['id'] in self.events:
                return Reply(409, {})
            key, event = data['id'], {}
        else:
            event = self.events.get(key)
            if event is None:
                return Reply(404, {})
            if method == 'GET':
                return Reply(200, event)
            if event['status'] == 'cancelled' and method == 'DELETE':
                return Reply(410, {})
        if params['sendUpdates'] == 'all':
            self.emails.append((method, key))
        if method == 'DELETE':
            event['status'] = 'cancelled'
            return Reply(204)
        event.update(data)
        if 'createRequest' in data.get('conferenceData', {}):
            assert params['conferenceDataVersion'] == 1
            status = 'pending' if self.meet_pending else 'success'
            event['conferenceData'] = {'createRequest': {'status': {'statusCode': status}}}
            if not self.meet_pending:
                event['hangoutLink'] = 'https://meet.google.com/fake'
        self.events[key] = event
        return Reply(200, event)

    def zoom(self, method, key, params, data):
        if method == 'GET':
            return Reply(200, {'meetings': list(self.meetings.values()), 'next_page_token': ''})
        if method == 'POST':
            number = 900000 + len(self.calls)
            self.meetings[str(number)] = {**data, 'id': number, 'join_url': f'https://zoom.us/j/{number}?pwd=fake'}
            return Reply(201, self.meetings[str(number)])
        if key not in self.meetings:
            return Reply(404, {})
        if method == 'PATCH':
            self.meetings[key].update(data)
        else:
            del self.meetings[key]
        return Reply(204)


@pytest.fixture
def providers(settings, monkeypatch):
    for name in ('GOOGLE_CALENDAR_CLIENT_ID', 'GOOGLE_CALENDAR_CLIENT_SECRET', 'GOOGLE_CALENDAR_REFRESH_TOKEN',
                 'ZOOM_ACCOUNT_ID', 'ZOOM_CLIENT_ID', 'ZOOM_CLIENT_SECRET'):
        setattr(settings, name, 'fake')
    settings.GOOGLE_CALENDAR_ID = 'primary'
    settings.GOOGLE_CALENDAR_ORGANIZER_EMAIL = 'interviews@example.test'
    settings.ZOOM_HOST_EMAIL = 'host@example.test'
    settings.ZOOM_MAX_CONCURRENT_MEETINGS = 1
    fake = Providers()
    monkeypatch.setattr(requests, 'request', fake.request)
    return fake


def use(data, provider):
    execute('UPDATE employees SET meeting_provider=%s WHERE id=%s', (provider, data['panel'][0][2]))


def row(interview):
    return fetch_one('SELECT * FROM interviews WHERE id=%s', (interview['id'],))


def due(interview):
    execute("UPDATE interviews SET next_sync_at=now()-interval '1 minute' WHERE id=%s", (interview['id'],))


def move(admin, data, interview, revision=1, days=5):
    start = timezone.now() + timedelta(days=days)
    response = post(admin[1], f"interviews/{interview['id']}/reschedule/", {
        'expected_revision': revision, 'reason': 'Private reason', 'starts_at': start.isoformat(),
        'ends_at': (start + timedelta(hours=1)).isoformat()})
    assert response.status_code == 200, response.content
    return response.json()


def cancel(admin, interview, revision=1):
    response = post(admin[1], f"interviews/{interview['id']}/cancel/",
                    {'expected_revision': revision, 'reason': 'Private reason'})
    assert response.status_code == 200, response.content
    return response.json()


def alerts():
    return fetch_one("SELECT COUNT(*) AS n FROM notifications WHERE title='Interview calendar booking failed'")['n']


def test_meet_event_invites_everyone_once_without_private_data(setup_interviews, admin, providers):
    data = setup_interviews
    interview = schedule(admin, data)
    assert sync_pending() == (1, 0)
    saved = admin[1].get(BASE + f"interviews/{interview['id']}/").json()
    assert saved['integration_status'] == 'synced' and saved['meeting_link'] == 'https://meet.google.com/fake'
    assert saved['sync_error'] is None and 'calendar_event_id' not in saved
    event = providers.events[UUID(interview['id']).hex]
    invited = [guest['email'] for guest in event['attendees']]
    assert len(invited) == len(set(invited)) == 4
    assert {'applicant@example.test', fetch_one('SELECT email FROM users WHERE id=%s', (admin[0].id,))['email']} <= set(invited)
    assert event['guestsCanSeeOtherGuests'] is False and event['visibility'] == 'private'
    assert event['summary'] == 'Interview: Engineer - Technical'
    text = event['summary'] + event['description']
    assert 'Synthetic Applicant' not in text and 'example.test' not in text
    assert ('zoom', 'POST') not in providers.calls
    # Nothing is due any more, and nobody is emailed again.
    assert sync_pending() == (0, 0) and len(providers.emails) == 1


def test_same_person_as_interviewer_and_scheduler_is_invited_once(setup_interviews, admin, providers):
    data = setup_interviews
    schedule(admin, data)
    execute('UPDATE interviews SET scheduled_by=%s', (data['panel'][0][0].id,))
    assert sync_pending() == (1, 0)
    assert len(next(iter(providers.events.values()))['attendees']) == 3


def test_move_and_cancel_change_the_same_event(setup_interviews, admin, providers):
    data = setup_interviews
    interview = schedule(admin, data)
    sync_pending()
    moved = move(admin, data, interview)
    assert moved['integration_status'] == 'pending'
    assert sync_pending() == (1, 0)
    assert len(providers.events) == 1
    event = next(iter(providers.events.values()))
    assert event['start']['dateTime'][:16] == row(interview)['starts_at'].isoformat()[:16]
    assert 'Private reason' not in str(event)
    cancel(admin, interview, 2)
    assert sync_pending() == (1, 0)
    assert event['status'] == 'cancelled' and row(interview)['meeting_link'] is None
    assert [method for method, _ in providers.emails] == ['POST', 'PATCH', 'DELETE']


def test_zoom_link_is_created_moved_and_deleted(setup_interviews, admin, providers):
    data = setup_interviews
    use(data, 'zoom')
    interview = schedule(admin, data)
    assert sync_pending() == (1, 0)
    link = row(interview)['meeting_link']
    event = next(iter(providers.events.values()))
    assert link.startswith('https://zoom.us/j/') and link in event['description'] and event['location'] == link
    assert 'conferenceData' not in event
    meeting = next(iter(providers.meetings.values()))
    assert meeting['duration'] == 60 and meeting['settings']['join_before_host'] is True
    move(admin, data, interview)
    assert sync_pending() == (1, 0)
    assert row(interview)['meeting_link'] == link and len(providers.meetings) == 1
    assert meeting['start_time'] == row(interview)['starts_at'].strftime('%Y-%m-%dT%H:%M:%SZ')
    cancel(admin, interview, 2)
    assert sync_pending() == (1, 0) and providers.meetings == {}


def test_zoom_meeting_deleted_by_hand_is_recreated_and_guests_get_the_new_link(setup_interviews, admin, providers):
    data = setup_interviews
    use(data, 'zoom')
    interview = schedule(admin, data)
    sync_pending()
    old = row(interview)['meeting_link']
    providers.meetings.clear()
    move(admin, data, interview)
    assert sync_pending() == (1, 0)
    new = row(interview)['meeting_link']
    assert new != old and next(iter(providers.events.values()))['location'] == new


def test_interrupted_attempt_reuses_existing_meeting_and_event(setup_interviews, admin, providers):
    data = setup_interviews
    use(data, 'zoom')
    interview = schedule(admin, data)
    sync_pending()
    # As if the worker stopped after both providers answered but before anything was saved.
    execute("""UPDATE interviews SET zoom_meeting_id=NULL,calendar_event_id=NULL,meeting_link=NULL,
        integration_status='pending' WHERE id=%s""", (interview['id'],))
    execute('UPDATE interviews SET sync_lease_until=NULL')
    assert sync_pending() == (1, 0)
    assert len(providers.meetings) == len(providers.events) == len(providers.emails) == 1


def test_calendar_failure_keeps_the_zoom_meeting(setup_interviews, admin, providers):
    data = setup_interviews
    use(data, 'zoom')
    interview = schedule(admin, data)
    providers.fail[('google', 'POST')] = 503
    assert sync_pending() == (0, 1)
    assert row(interview)['zoom_meeting_id'] and row(interview)['integration_status'] == 'pending'
    providers.fail.clear()
    due(interview)
    assert sync_pending() == (1, 0) and len(providers.meetings) == 1


def test_in_person_books_calendar_without_a_link(setup_interviews, admin, providers):
    data = setup_interviews
    use(data, 'in_person')
    interview = schedule(admin, data)
    assert sync_pending() == (1, 0)
    assert row(interview)['meeting_link'] is None and row(interview)['integration_status'] == 'synced'
    assert 'conferenceData' not in next(iter(providers.events.values()))


def test_pending_meet_link_is_collected_later_without_another_email(setup_interviews, admin, providers):
    interview = schedule(admin, setup_interviews)
    providers.meet_pending = True
    assert sync_pending() == (0, 1)
    assert row(interview)['sync_error'] == 'google_meet_link_pending'
    event = next(iter(providers.events.values()))
    event['conferenceData'] = {'entryPoints': [{'entryPointType': 'video', 'uri': 'https://meet.google.com/late'}]}
    due(interview)
    assert sync_pending() == (1, 0)
    assert row(interview)['meeting_link'] == 'https://meet.google.com/late' and len(providers.emails) == 1


@pytest.mark.parametrize('failure,code', [
    (503, 'google_calendar_http_503'), (429, 'google_calendar_http_429'),
    (requests.ConnectionError('applicant@example.test'), 'google_calendar_unavailable'),
])
def test_temporary_failures_back_off_then_alert_hr_once_and_can_be_retried(
        setup_interviews, admin, staff, providers, failure, code):
    data = setup_interviews
    interview = schedule(admin, data)
    providers.fail[('google', 'POST')] = failure
    for attempt in range(1, MAX_ATTEMPTS + 1):
        assert sync_pending() == (0, 1)
        saved = row(interview)
        assert saved['sync_attempts'] == attempt and saved['sync_error'] == code
        if attempt < MAX_ATTEMPTS:
            assert saved['integration_status'] == 'pending' and alerts() == 0
            assert sync_pending() == (0, 0)  # Not due before its wait is over.
            due(interview)
    assert saved['integration_status'] == 'failed' and alerts() == 1
    due(interview)
    assert sync_pending() == (0, 0)
    path = f"interviews/{interview['id']}/retry-sync/"
    assert data['panel'][0][1].post(BASE + path).status_code == 403
    assert staff(csrf=True)[1].post(BASE + path).status_code == 403
    response = admin[1].post(BASE + path)
    assert response.status_code == 200 and response.json()['integration_status'] == 'pending'
    assert admin[1].post(BASE + path).status_code == 409
    providers.fail.clear()
    assert sync_pending() == (1, 0) and len(providers.events) == 1


def test_permanent_and_credential_failures(setup_interviews, admin, providers, settings):
    data = setup_interviews
    interview = schedule(admin, data)
    providers.fail[('token', 'POST')] = 400  # Google's answer to a revoked refresh token.
    assert sync_pending() == (0, 1)
    assert row(interview)['sync_error'] == 'google_calendar_auth_failed' and row(interview)['integration_status'] == 'pending'
    providers.fail = {('google', 'POST'): 400}
    due(interview)
    assert sync_pending() == (0, 1)
    assert row(interview)['integration_status'] == 'failed' and alerts() == 1
    stored = str(fetch_all('SELECT * FROM interviews')) + str(fetch_all('SELECT * FROM notifications'))
    assert 'secret' not in stored and 'applicant@example.test' not in stored


def test_missing_zoom_setup_fails_clearly(setup_interviews, admin, providers, settings):
    data = setup_interviews
    settings.ZOOM_CLIENT_SECRET = ''
    use(data, 'zoom')
    interview = schedule(admin, data)
    assert sync_pending() == (0, 1)
    assert row(interview)['integration_status'] == 'failed' and row(interview)['sync_error'] == 'zoom_not_configured'
    assert providers.events == {}  # No invitation without a working link.
    cancel(admin, interview)
    assert sync_pending() == (1, 0)


def test_change_during_delivery_is_applied_next(setup_interviews, admin, providers):
    data = setup_interviews
    interview = schedule(admin, data)
    providers.before = lambda: cancel(admin, interview)
    # First pass creates the stale booking, the second pass immediately removes it.
    assert sync_pending() == (2, 0)
    assert next(iter(providers.events.values()))['status'] == 'cancelled'
    assert row(interview)['integration_status'] == 'synced' and row(interview)['meeting_link'] is None


def test_unexpected_error_does_not_stop_other_interviews(setup_interviews, admin, submit, providers, monkeypatch, caplog):
    data = setup_interviews
    first = schedule(admin, data)
    _, application = submit(job=data['job'], email='second@example.test')
    execute("UPDATE applications SET stage='screened' WHERE id=%s", (application['id'],))
    start = timezone.now() + timedelta(days=9)
    second = schedule(admin, {**data, 'application': application}, starts_at=start.isoformat(),
                      ends_at=(start + timedelta(hours=1)).isoformat())
    real = q.invitation

    def broken(application_id):
        if str(application_id) == str(data['application']['id']):
            raise KeyError('applicant@example.test')
        return real(application_id)
    monkeypatch.setattr(q, 'invitation', broken)
    assert sync_pending() == (1, 1)
    assert row(first)['sync_error'] == 'unexpected_error' and row(second)['integration_status'] == 'synced'
    assert 'applicant@example.test' not in caplog.text


def test_only_live_candidates_are_invited_but_cancellation_always_works(setup_interviews, admin, providers):
    data = setup_interviews
    interview = schedule(admin, data)
    execute("UPDATE applications SET stage='on_hold'")
    assert sync_pending() == (0, 0)
    execute("UPDATE applications SET stage='interviewing'")
    assert sync_pending() == (1, 0)
    execute("UPDATE applications SET stage='rejected'")
    start = timezone.now() + timedelta(days=5)
    assert post(admin[1], f"interviews/{interview['id']}/reschedule/", {
        'expected_revision': 1, 'reason': 'x', 'starts_at': start.isoformat(),
        'ends_at': (start + timedelta(hours=1)).isoformat()}).status_code == 409
    cancel(admin, interview)
    assert sync_pending() == (1, 0)
    assert next(iter(providers.events.values()))['status'] == 'cancelled'


def test_past_interviews_are_not_invited_and_late_cancel_is_silent(setup_interviews, admin, providers):
    interview = schedule(admin, setup_interviews)
    sync_pending()
    finish(interview)
    execute("UPDATE interviews SET integration_status='pending',sync_lease_until=NULL")
    assert sync_pending() == (0, 0)
    cancel(admin, interview)
    assert sync_pending() == (1, 0) and len(providers.emails) == 1


def test_live_lease_blocks_a_second_worker_and_expires(setup_interviews, admin, providers):
    interview = schedule(admin, setup_interviews)
    first = q.claim()
    assert str(first['id']) == interview['id'] and q.claim() is None
    execute("UPDATE interviews SET sync_lease_until=now()-interval '1 second'")
    assert q.claim()['id'] == first['id']
    # The slow first worker can no longer record a result.
    assert q.complete(first) is None and q.fail(first, 'late', True, 1) is None


def test_zoom_host_capacity(setup_interviews, admin, staff, submit, providers, settings):
    data = setup_interviews
    use(data, 'zoom')
    values = booking(data)
    path = 'applications/{}/interviews/'
    first = post(admin[1], path.format(data['application']['id']), {**values, 'panel_ids': values['panel_ids'][:1]}).json()
    execute("UPDATE employees SET meeting_provider='zoom'")
    _, application = submit(job=data['job'], email='second@example.test')
    execute("UPDATE applications SET stage='screened' WHERE id=%s", (application['id'],))
    other = {**values, 'panel_ids': values['panel_ids'][1:]}
    response = post(admin[1], path.format(application['id']), other)
    assert response.status_code == 409 and 'Zoom host' in response.content.decode()
    # Moving an interview does not collide with itself.
    move(admin, data, first)
    execute('UPDATE interviews SET starts_at=%s,ends_at=%s', (values['starts_at'], values['ends_at']))
    settings.ZOOM_MAX_CONCURRENT_MEETINGS = 2
    assert post(admin[1], path.format(application['id']), other).status_code == 201


def test_sync_command(setup_interviews, admin, providers, settings):
    interview = schedule(admin, setup_interviews)
    output = io.StringIO()
    with pytest.raises(CommandError):
        call_command('sync_interviews', limit=0)
    call_command('sync_interviews', stdout=output)
    assert output.getvalue().strip() == 'Synced 1 interviews; 0 attempts failed.'
    settings.GOOGLE_CALENDAR_REFRESH_TOKEN = ''
    move(admin, setup_interviews, interview)
    with pytest.raises(CommandError):
        call_command('sync_interviews')
    assert row(interview)['integration_status'] == 'pending' and row(interview)['sync_attempts'] == 0


def test_loopback_accepts_only_our_state():
    with HTTPServer(('127.0.0.1', 0), BaseHTTPRequestHandler) as server:
        address, seen = f'http://127.0.0.1:{server.server_port}/', []

        def browser():
            for query in ('?state=wrong&code=stolen', '?state=right&code=good'):
                try:
                    with urlopen(address + query, timeout=10) as response:
                        seen.append(response.status)
                except HTTPError as exc:
                    seen.append(exc.code)
        thread = Thread(target=browser)
        thread.start()
        assert authorize.receive_code(server, 'right', timeout=20) == 'good'
        thread.join(timeout=10)
        assert seen == [400, 200]
        with pytest.raises(CommandError):
            authorize.receive_code(server, 'right', timeout=0)


@pytest.mark.parametrize('email,scope,valid', [
    ('interviews@example.test', authorize.SCOPE, True),
    ('someone@example.test', authorize.SCOPE, False),
    ('interviews@example.test', 'openid email', False),
])
def test_authorize_command(providers, monkeypatch, email, scope, valid):
    sent = {}

    def token(method, url, **kwargs):
        sent.update(kwargs['data'])
        return Reply(200, {'id_token': 'fake', 'refresh_token': 'fake-refresh', 'scope': scope})
    monkeypatch.setattr(requests, 'request', token)
    monkeypatch.setattr(authorize, 'receive_code', lambda server, state: 'code')
    monkeypatch.setattr(authorize.id_token, 'verify_oauth2_token', lambda *args, **kwargs: {'email': email})
    output = io.StringIO()
    if not valid:
        with pytest.raises(CommandError):
            call_command('authorize_interview_calendar', stdout=output)
        assert 'fake-refresh' not in output.getvalue()
        return
    call_command('authorize_interview_calendar', stdout=output)
    address = next(line for line in output.getvalue().splitlines() if line.startswith('https://accounts.google.com'))
    asked = parse_qs(urlsplit(address).query)
    assert asked['access_type'] == ['offline'] and asked['code_challenge_method'] == ['S256']
    assert asked['redirect_uri'] == [sent['redirect_uri']] and sent['code_verifier']
    assert 'GOOGLE_CALENDAR_REFRESH_TOKEN=fake-refresh' in output.getvalue()


def test_migration_reverses_and_reapplies():
    from pathlib import Path
    scripts = Path(authorize.__file__).resolve().parents[2] / 'schema'
    with connection.cursor() as cursor:
        for name in ('0008_interview_sync_down', '0008_interview_sync'):
            cursor.execute((scripts / f'{name}.sql').read_text(encoding='utf-8'))
    assert fetch_one("SELECT COUNT(*) AS n FROM information_schema.columns WHERE table_name='interviews' AND column_name LIKE '%%sync%%'", ())['n'] == 4

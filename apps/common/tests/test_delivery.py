"""Email and Slack delivery with stand-ins for the mail server and Slack."""
import json
import os
import subprocess
import sys
from smtplib import SMTPAuthenticationError, SMTPRecipientsRefused

import pytest
from django.core import mail
from django.core.management import CommandError, call_command

from apps.common.configuration import validate_delivery
from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.queries import messaging
from apps.common.services.delivery import send_pending
from apps.recruitment.integrations import http

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def ready(settings):
    settings.SITE_URL = 'https://intranet.example.test'
    settings.SMTP_HOST, settings.EMAIL_FROM = 'smtp.example.test', 'Pravi <intranet@example.test>'
    settings.SLACK_BOT_TOKEN = ''


@pytest.fixture
def slack(settings, monkeypatch):
    settings.SLACK_BOT_TOKEN, settings.SMTP_HOST = 'xoxb-test', ''
    calls, answers = [], {'users.lookupByEmail': {'ok': True, 'user': {'id': 'U1'}}, 'chat.postMessage': {'ok': True}}

    class Response:
        status_code = 200

        def __init__(self, method):
            self.method = method

        def json(self):
            return answers[self.method]

    def request(verb, url, *, timeout, data, headers):
        assert headers == {'Authorization': 'Bearer xoxb-test'}
        method = url.rpartition('/')[2]
        calls.append((method, data))
        return Response(method)
    monkeypatch.setattr(http.requests, 'request', request)
    return calls, answers


def queue(key='one', channel='email', **changes):
    values = {'to_email': f'{key}@example.test', 'subject': f'Subject {key}', 'body': 'Body', 'data': {'link': '/leave/1'}, **changes}
    messaging.enqueue(dedupe_key=key, application_id=None, created_by=None, channel=channel, **values)


def state(key='one'):
    return fetch_one("""SELECT status,attempts,last_error,sent_at,lease_until,
        round(extract(epoch FROM next_attempt_at-clock_timestamp())/60) AS wait FROM email_outbox WHERE dedupe_key=%s""", (key,))


def break_mail(monkeypatch, error):
    def fail(self, *args, **kwargs):
        raise error
    monkeypatch.setattr('django.core.mail.EmailMessage.send', fail)


def test_email_is_sent_once_with_a_full_link(capsys):
    queue(subject='Leave from A\nBcc: x@evil.test')
    execute("UPDATE email_outbox SET cc_emails=%s::jsonb", (json.dumps(['copy@example.test']),))
    call_command('send_messages')
    call_command('send_messages')
    assert 'Sent 1, postponed 0, failed 0.' in capsys.readouterr().out
    message, = mail.outbox
    assert (message.to, message.cc, message.from_email) == (['one@example.test'], ['copy@example.test'], 'Pravi <intranet@example.test>')
    assert message.subject == 'Leave from A Bcc: x@evil.test'
    assert message.body == 'Body\n\nhttps://intranet.example.test/leave/1'
    message_id = fetch_one('SELECT id FROM email_outbox')['id']
    assert message.message()['Message-ID'] == f'<{message_id}@example.test>'
    assert state()['status'] == 'sent' and state()['sent_at'] and state()['lease_until'] is None


def test_messages_wait_until_a_channel_is_set_up(settings, capsys):
    settings.SMTP_HOST = ''
    queue()
    queue('chat', 'slack')
    call_command('send_messages')
    assert 'not set up' in capsys.readouterr().out
    settings.SMTP_HOST = 'smtp.example.test'
    assert send_pending()['sent'] == 1
    assert (state()['status'], state('chat')['status'], state('chat')['attempts']) == ('sent', 'queued', 0)


def test_mail_server_failure_postpones_and_does_not_try_the_rest(monkeypatch):
    queue()
    queue('two')
    break_mail(monkeypatch, SMTPAuthenticationError(535, b'private server answer'))
    waits = []
    for _ in range(8):
        execute("UPDATE email_outbox SET next_attempt_at='2000-01-01' WHERE dedupe_key='one'")
        assert send_pending() == {'sent': 0, 'postponed': 1, 'failed': 0}
        waits.append(int(state()['wait']))
    assert waits == [1, 2, 4, 8, 16, 32, 60, 60]
    assert (state()['status'], state()['last_error'], state('two')['attempts']) == ('queued', 'email_unavailable', 0)


@pytest.mark.parametrize('error,status,code', [
    (SMTPRecipientsRefused({'one@example.test': (550, b'no such user')}), 'failed', 'email_address_refused'),
    (SMTPRecipientsRefused({'one@example.test': (450, b'try later')}), 'queued', 'email_address_refused'),
    (TimeoutError('private host'), 'queued', 'email_unavailable'),
    (ValueError('private text'), 'failed', 'unexpected_error'),
])
def test_errors_are_stored_as_fixed_codes(monkeypatch, error, status, code):
    queue()
    break_mail(monkeypatch, error)
    send_pending()
    assert (state()['status'], state()['last_error']) == (status, code)


def test_one_refused_address_does_not_stop_the_others(monkeypatch):
    original = mail.EmailMessage.send

    def send(self, *args, **kwargs):
        if self.to == ['one@example.test']:
            raise SMTPRecipientsRefused({'one@example.test': (550, b'')})
        return original(self, *args, **kwargs)
    monkeypatch.setattr('django.core.mail.EmailMessage.send', send)
    queue()
    queue('two')
    assert send_pending() == {'sent': 1, 'postponed': 0, 'failed': 1}


def test_old_messages_are_not_sent_when_delivery_is_turned_on():
    queue()
    queue('recent')
    execute("UPDATE email_outbox SET created_at=now()-interval '8 days' WHERE dedupe_key='one'")
    assert send_pending() == {'sent': 1, 'postponed': 0, 'failed': 1}
    assert (state()['status'], state()['last_error']) == ('failed', 'expired')


def test_a_message_being_sent_is_not_taken_twice_but_a_crash_releases_it():
    queue()
    first = messaging.claim('email')
    assert messaging.claim('email') is None
    execute("UPDATE email_outbox SET lease_until=now()-interval '1 second'")
    second = messaging.claim('email')
    messaging.finish(first, 'failed', error='late')  # The slow first worker no longer owns the message.
    assert state()['status'] == 'queued'
    messaging.finish(second, 'sent')
    assert (state()['status'], state()['attempts']) == ('sent', 2)


def test_slack_message_goes_to_the_person_with_that_email(slack):
    calls, _ = slack
    queue(channel='slack', body='A & B <!channel>')
    assert send_pending()['sent'] == 1
    assert calls[0] == ('users.lookupByEmail', {'email': 'one@example.test'})
    assert calls[1][1]['channel'] == 'U1'
    assert calls[1][1]['text'] == 'A &amp; B &lt;!channel&gt;\n\nhttps://intranet.example.test/leave/1'


@pytest.mark.parametrize('error,status,code', [
    ('users_not_found', 'failed', 'slack_users_not_found'), ('invalid_auth', 'queued', 'slack_invalid_auth'),
    ('Private: text', 'queued', 'slack_invalid_response'),
])
def test_slack_errors(slack, error, status, code):
    slack[1]['users.lookupByEmail'] = {'ok': False, 'error': error}
    queue(channel='slack')
    send_pending()
    assert (state()['status'], state()['last_error']) == (status, code)


@pytest.mark.parametrize('change,message', [
    ({'SMTP_SECURITY': 'none'}, 'SMTP_SECURITY'), ({'EMAIL_FROM': ''}, 'EMAIL_FROM'),
    ({'SITE_URL': ''}, 'SITE_URL'), ({'SITE_URL': 'http://intranet.example.test'}, 'SITE_URL'),
])
def test_production_checks_delivery_settings(change, message):
    values = {'SMTP_SECURITY': 'starttls', 'SMTP_HOST': 'smtp', 'EMAIL_FROM': 'a@b.test', 'SLACK_BOT_TOKEN': '',
              'SITE_URL': 'https://intranet.example.test'}
    validate_delivery(values)
    validate_delivery({**values, 'SMTP_HOST': '', 'EMAIL_FROM': '', 'SITE_URL': ''})
    with pytest.raises(RuntimeError, match=message):
        validate_delivery({**values, **change})


def test_every_alert_type_has_a_link():
    from apps.common.services.messaging import staff_alert
    from apps.common.tests.test_authentication import create_user
    user_id = create_user(role='hr', permissions=())
    staff_alert(key='k', recipient={'user_id': user_id, 'email': 'hr@example.test'}, application_id=None, title='Task')
    assert send_pending()['sent'] == 1
    assert 'https://intranet.example.test/recruitment/applications/' in mail.outbox[0].body
    assert len(fetch_all('SELECT id FROM email_outbox')) == 1


# Staging sends every email to testers

def test_redirected_email_reaches_only_the_testers(settings):
    settings.EMAIL_REDIRECT_TO = ('tester@example.test', 'second@example.test')
    queue('approver')
    execute("UPDATE email_outbox SET cc_emails=%s::jsonb", (json.dumps(['copy@example.test']),))
    call_command('send_messages')
    message, = mail.outbox
    assert message.recipients() == ['tester@example.test', 'second@example.test'] and message.cc == []
    assert message.subject == '[For approver@example.test] Subject approver'
    assert message.body == 'Body\n\nhttps://intranet.example.test/leave/1\n\nCopied: copy@example.test'
    assert fetch_one('SELECT to_email FROM email_outbox')['to_email'] == 'approver@example.test'


def test_test_email_command(settings, monkeypatch, capsys):
    with pytest.raises(CommandError, match='--to'):
        call_command('send_test_email')
    call_command('send_test_email', to='me@example.test')
    settings.EMAIL_REDIRECT_TO = ('tester@example.test',)
    call_command('send_test_email')
    assert [message.to for message in mail.outbox] == [['me@example.test'], ['tester@example.test']]
    break_mail(monkeypatch, SMTPAuthenticationError(535, b'secret server text'))
    with pytest.raises(CommandError, match='^email_unavailable: SMTPAuthenticationError 535$'):
        call_command('send_test_email')
    settings.SMTP_HOST = ''
    with pytest.raises(CommandError, match='SMTP_HOST'):
        call_command('send_test_email')


@pytest.mark.parametrize('module,change,error', [
    ('staging', {'SMTP_HOST': 'smtp.example.test'}, 'EMAIL_REDIRECT_TO must name'),
    ('staging', {'SMTP_HOST': 'smtp.example.test', 'EMAIL_REDIRECT_TO': 'a@example.test, b@example.test'}, None),
    ('staging', {'EMAIL_REDIRECT_TO': 'not an address'}, 'separated by commas'),
    ('staging', {}, None),
    ('production', {'EMAIL_REDIRECT_TO': 'a@example.test'}, 'must not be set in production'),
    ('production', {'SMTP_HOST': 'smtp.example.test'}, None),
])
def test_startup_refuses_an_unsafe_redirect(module, change, error):
    from apps.common.security.tests.test_crypto import PRODUCTION
    environment = {**os.environ, **PRODUCTION, 'EMAIL_FROM': 'x@example.test', 'SITE_URL': 'https://intranet.example.test',
                   'SMTP_HOST': '', 'EMAIL_REDIRECT_TO': '', **change, 'DJANGO_SETTINGS_MODULE': f'config.settings.{module}'}
    result = subprocess.run([sys.executable, '-c', 'from django.conf import settings as s; print(len(s.EMAIL_REDIRECT_TO))'],
                            env=environment, capture_output=True, text=True, timeout=60)
    if error:
        assert result.returncode and error in result.stderr
    else:
        assert result.stdout.strip() == str(len([a for a in change.get('EMAIL_REDIRECT_TO', '').split(',') if a])), result.stderr


# The Pravi look

def sent_page(**message):
    queue(**message)
    call_command('send_messages')
    message = mail.outbox[-1].message()
    return message, message.get_body(('html',)).get_content()


def test_every_email_carries_the_logo_inside_it():
    message, page = sent_page(subject='A <b>name</b>', body='First line\nSecond\n\n<script>x</script>')
    logo, = [part for part in message.walk() if part.get_content_type() == 'image/png']
    assert logo['Content-ID'] == '<logo@pravi>' and 'src="cid:logo@pravi"' in page and logo.get_content()[:4] == b'\x89PNG'
    assert message.get_body(('plain',)).get_content().startswith('First line')
    assert 'A &lt;b&gt;name&lt;/b&gt;' in page and '<script>' not in page and 'First line<br>Second' in page
    assert '>Open in the intranet</a>' in page and 'Pravi Intranet' in page
    assert [part.get_content_type() for part in message.walk()] == [
        'multipart/alternative', 'text/plain', 'multipart/related', 'text/html', 'image/png']


def test_letters_to_candidates_do_not_mention_the_intranet():
    _, page = sent_page(subject='Your application', body='Dear A\n\nSee https://pravi.example.test/jobs', data={'candidate_name': 'A'})
    assert 'ntranet' not in page and '<h1 ' not in page and 'href="https://pravi.example.test/jobs"' in page


def test_staff_email_without_a_page_of_its_own_has_no_button():
    _, page = sent_page(subject='Interview feedback pending', body='https://x.example.test/a', data={'kind': 'feedback_digest'})
    assert 'Open in the intranet' not in page and '<h1 ' in page


def test_a_letter_to_a_candidate_keeps_its_formatting():
    queue(body='Dear **Asha**,\n\n- <u>One</u>\n- <b>Two</b>\n\nSee https://pravi.example.test/jobs', data={'formatted': True})
    queue('two', body='**Not** a letter')
    call_command('send_messages')
    letter, other = sorted(mail.outbox, key=lambda message: message.to)
    assert letter.body == 'Dear Asha,\n\n• One\n• <b>Two</b>\n\nSee https://pravi.example.test/jobs' and 'href="https://pravi.example.test/jobs"' in letter.alternatives[0][0]
    (page, kind), = letter.alternatives
    assert kind == 'text/html' and '<strong>Asha</strong>' in page and '><u>One</u></li>' in page and '&lt;b&gt;Two' in page
    assert 'ntranet' not in page and '<ul style=' in page and '<p style=' in page
    assert other.body.startswith('**Not** a letter') and '**Not** a letter' in other.alternatives[0][0]

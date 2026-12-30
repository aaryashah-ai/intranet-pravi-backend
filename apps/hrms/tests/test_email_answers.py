"""Approve and Reject in the emails to the approver."""
import re
from urllib.parse import parse_qs, urlsplit

import pytest
from django.core import mail, signing
from django.core.management import call_command

from apps.common.db.queries import execute, fetch_one
from apps.hrms.services import email_answers, escalation
from .test_protections import API, ask, browser, people, send  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def mail_server(settings):
    settings.SITE_URL = 'https://intranet.example.test'
    settings.SMTP_HOST, settings.EMAIL_FROM = 'smtp.example.test', 'intranet@example.test'


def emails():
    """What was sent since the last look, by the first part of the address."""
    mail.outbox.clear()
    call_command('send_messages')
    return {message.to[0].split('@')[0]: message for message in mail.outbox}


def page(message):
    return message.alternatives[0].content


def buttons(message):
    return dict(re.findall(r'<a href="([^"]+)"[^>]*>([^<]+)</a>', page(message).replace('&amp;', '&'))) if message.alternatives else {}


def key_of(message):
    address = next(link for link, label in buttons(message).items() if label == 'Approve')
    return parse_qs(urlsplit(address).query)['key'][0]


def accept(user, request_id, key):
    return send(user, f'leave/approvals/{request_id}/accept-from-email', key=key)


def test_accept_in_the_email_approves_and_tells_the_applicant(people):  # noqa: F811
    request_id = ask(people, cc_employee_ids=[people['ids']['other']])
    sent = emails()
    message = sent['manager']
    assert sorted(buttons(message).values()) == ['Approve', 'Reject'] and not message.cc
    reject = next(link for link, label in buttons(message).items() if label == 'Reject')
    assert reject == f'https://intranet.example.test/leave/approvals/{request_id}?answer=reject'
    assert 'Approve: https://' in message.body  # Also for mail programs without HTML.
    assert list(buttons(sent['other']).values()) == ['Open in the intranet']
    for text in (message.body, page(message)):
        assert 'medical' not in text.lower()
    answer = accept(people['manager'], request_id, key_of(message))
    assert (answer.status_code, answer.json()['status']) == (200, 'approved')
    told = emails()
    assert set(told) == {'employee', 'other'} and told['employee'].subject.startswith('Leave request approved')
    assert accept(people['manager'], request_id, key_of(message)).status_code == 409  # Pressed twice.


def test_opening_the_link_changes_nothing(people):  # noqa: F811
    request_id = ask(people)
    key = key_of(emails()['manager'])
    assert browser(people['manager']).get(f'{API}leave/approvals/{request_id}/accept-from-email?key={key}').status_code == 405
    assert fetch_one('SELECT status FROM leave_requests')['status'] == 'pending'


def test_the_button_works_only_for_the_approver_and_this_request(people, monkeypatch):  # noqa: F811
    request_id = ask(people, days=1)
    key = key_of(emails()['manager'])
    for name in ('employee', 'other', 'hr'):
        assert accept(people[name], request_id, key).status_code == 403
    other = ask(people, offset=21)
    assert accept(people['manager'], other, key).status_code == 400
    assert accept(people['manager'], request_id, key[:-2] + 'xx').status_code == 400
    # A key someone makes themself is worthless without the site's secret, and so is one for another purpose.
    forged = signing.dumps([str(people['manager'].id), str(request_id), None], salt='other')
    assert accept(people['manager'], request_id, forged).status_code == 400
    monkeypatch.setattr(email_answers, 'MAX_AGE_SECONDS', -1)
    assert accept(people['manager'], request_id, key).status_code == 400
    assert fetch_one("SELECT COUNT(*) AS n FROM leave_requests WHERE status='pending'")['n'] == 2


def test_a_moved_request_is_accepted_by_whoever_decides_it_now(people):  # noqa: F811
    request_id = ask(people)
    old = key_of(emails()['manager'])
    execute('UPDATE leave_requests SET approver_id=%s WHERE id=%s', (people['ids']['new_manager'], request_id))
    assert accept(people['manager'], request_id, old).status_code == 403


def test_escalated_requests_and_withdrawals_have_buttons_too(people):  # noqa: F811
    request_id = ask(people)
    execute("UPDATE leave_requests SET requested_at=now()-interval '20 days'")
    escalation.run_escalation_sweep(actor=people['hr'])
    sent = emails()
    message = next(m for m in mail.outbox if m.to == [people['hr'].email])
    assert accept(people['hr'], request_id, key_of(message)).json()['status'] == 'approved'
    assert list(buttons(sent['employee']).values()) == ['Open in the intranet']
    emails()
    assert send(people['employee'], f'leave/requests/{request_id}/withdrawals', reason='Plans changed').status_code == 201
    message, = emails().values()
    assert 'Plans changed' not in message.body + page(message)
    owner = next(user for user in people.values() if getattr(user, 'email', '') == message.to[0])
    assert accept(owner, request_id, key_of(message)).json()['status'] == 'cancelled'


def test_names_are_escaped_and_nothing_secret_is_stored(people):  # noqa: F811
    execute("UPDATE users SET name='<b>Eve</b>' WHERE id=%s", (people['employee'].id,))
    ask(people)
    assert '&lt;b&gt;Eve' in page(emails()['manager']) and '<b>Eve' not in page(mail.outbox[0])
    stored = fetch_one("SELECT data::text AS data FROM email_outbox WHERE channel='email' LIMIT 1")['data']
    assert 'answer_by' in stored and 'key' not in stored

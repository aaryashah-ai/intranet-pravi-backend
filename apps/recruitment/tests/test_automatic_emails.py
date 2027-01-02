"""Automatic interview and feedback emails: who gets which, when, and what an admin may write."""
import io
import json
from datetime import datetime, timedelta, timezone as utc
from uuid import uuid4

import pytest
from django.core import mail
from django.core.management import call_command
from django.db import connection
from django.utils import timezone

from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.recruitment.services import interviews as service
from apps.recruitment.services.automatic_emails import EMAILS, sample
from apps.recruitment.services.email_design import fill, plain_text
from apps.recruitment.services.interview_sync import sync_pending
from .test_interview_sync import cancel, due, move, providers, row  # noqa: F401
from .test_interviews import BASE, finish, make_panel, post, schedule, setup_interviews  # noqa: F401

pytestmark = pytest.mark.django_db
AUTO = BASE + 'automatic-emails/'


@pytest.fixture(autouse=True)
def mail_ready(settings):
    settings.SITE_URL = 'https://intranet.example.test'
    settings.SMTP_HOST, settings.EMAIL_FROM, settings.SLACK_BOT_TOKEN = 'smtp.example.test', 'Pravi <hr@example.test>', ''


def told(interview, revision=None):
    """(kind, address) of every email that was queued and not replaced."""
    return sorted((r['mail_kind'], r['to_email']) for r in fetch_all("""SELECT mail_kind,to_email FROM email_outbox WHERE interview_id=%s
        AND last_error IS DISTINCT FROM 'superseded' AND (%s::int IS NULL OR interview_revision=%s)""", (interview['id'], revision, revision)))


def address(actor):
    return fetch_one('SELECT email FROM users WHERE id=%s', (actor.id,))['email']


def everyone(data, admin):
    return ['applicant@example.test', address(admin[0]), *(address(p[0]) for p in data['panel'])]


def expected(kind, addresses):
    return sorted((kind, a) for a in addresses)


def email(interview, to, kind='scheduled'):
    return fetch_one('SELECT * FROM email_outbox WHERE interview_id=%s AND to_email=%s AND mail_kind=%s', (interview['id'], to, kind))


def change(admin, data, interview, revision=1, panel=None, days=5, minutes=60):
    start = (timezone.now() + timedelta(days=days)).replace(microsecond=0)
    values = {'expected_revision': revision, 'reason': 'Secret reason', 'starts_at': start.isoformat(), 'ends_at': (start + timedelta(minutes=minutes)).isoformat()}
    response = post(admin[1], f"interviews/{interview['id']}/reschedule/", {**values, **({'panel_ids': [str(p) for p in panel]} if panel else {})})
    assert response.status_code == 200, response.content
    return response.json()


def same_time(admin, interview, panel, revision=1):
    now = row(interview)
    response = post(admin[1], f"interviews/{interview['id']}/reschedule/", {
        'expected_revision': revision, 'reason': 'Secret reason', 'starts_at': now['starts_at'].isoformat(), 'ends_at': now['ends_at'].isoformat(),
        'panel_ids': [str(p) for p in panel]})
    assert response.status_code == 200, response.content


def test_everybody_gets_one_email_with_the_link_after_the_calendar_booking(setup_interviews, admin, providers):
    data = setup_interviews
    interview = schedule(admin, data)
    assert told(interview) == [] and fetch_one('SELECT COUNT(*) AS n FROM email_outbox WHERE interview_id IS NULL')['n'] == 0
    assert sync_pending() == (1, 0)
    assert sync_pending() == (0, 0)
    assert told(interview) == expected('scheduled', everyone(data, admin))
    assert fetch_one("SELECT COUNT(*) AS n FROM notifications WHERE title LIKE 'Interview scheduled: %%, round 1, %%'")['n'] == 3
    call_command('send_messages', stdout=io.StringIO())
    assert len(mail.outbox) == 4
    letter = next(m for m in mail.outbox if m.to == ['applicant@example.test'])
    page = letter.message().get_body(('html',)).get_content()
    assert 'href="https://meet.google.com/fake"' in page and 'Synthetic Applicant' in page and '{{' not in page + letter.subject + letter.body
    assert 'https://meet.google.com/fake' in letter.body and '<' not in letter.body
    assert letter.reply_to == [address(admin[0])]
    # Candidates have no account.
    assert 'ntranet' not in page and 'example.test/recruitment' not in page
    staff = next(m for m in mail.outbox if m.to == [address(data['panel'][0][0])])
    assert 'Synthetic Applicant' in staff.subject and f"/recruitment/applications/{data['application']['id']}" in staff.body and staff.reply_to == []


def test_no_email_while_google_fails(setup_interviews, admin, providers):
    interview = schedule(admin, setup_interviews)
    providers.fail[('google', 'POST')] = 500
    assert sync_pending() == (0, 1) and told(interview) == []
    providers.fail.clear()
    due(interview)
    assert sync_pending() == (1, 0) and len(told(interview)) == 4


def test_new_time_reaches_everybody_and_hides_the_reason_from_the_candidate(setup_interviews, admin, providers):
    data = setup_interviews
    interview = schedule(admin, data)
    sync_pending()
    call_command('send_messages', stdout=io.StringIO())
    before = row(interview)['starts_at']
    change(admin, data, interview)
    sync_pending()
    assert told(interview, 2) == expected('rescheduled', everyone(data, admin))
    letter, staff = email(interview, 'applicant@example.test', 'rescheduled'), email(interview, address(data['panel'][0][0]), 'rescheduled')
    assert 'Secret reason' not in letter['body'] + letter['body_html'] and 'Secret reason' in staff['body']
    from apps.recruitment.services.automatic_emails import day
    assert day(before) in letter['body'] and day(row(interview)['starts_at']) in letter['body']


def test_only_a_new_length_is_told_too(setup_interviews, admin, providers):
    data = setup_interviews
    interview = schedule(admin, data)
    change(admin, data, interview)
    sync_pending()
    call_command('send_messages', stdout=io.StringIO())
    now = row(interview)
    post(admin[1], f"interviews/{interview['id']}/reschedule/", {'expected_revision': 2, 'reason': 'Longer', 'starts_at': now['starts_at'].isoformat(),
                                                                 'ends_at': (now['ends_at'] + timedelta(minutes=30)).isoformat()})
    sync_pending()
    assert len(told(interview, 3)) == 4


def test_change_before_the_first_email_left_still_reads_scheduled_once(setup_interviews, admin, providers):
    data = setup_interviews
    interview = schedule(admin, data)
    sync_pending()  # Queued, but the mail server has not taken them yet.
    change(admin, data, interview)
    sync_pending()
    assert told(interview) == expected('scheduled', everyone(data, admin))
    change(admin, data, interview, revision=2, days=6)
    sync_pending()
    call_command('send_messages', stdout=io.StringIO())
    assert len(mail.outbox) == 4 and told(interview) == expected('scheduled', everyone(data, admin))


def test_waiting_new_time_is_replaced_and_names_the_time_people_know(setup_interviews, admin, providers):
    from apps.recruitment.services.automatic_emails import day
    data = setup_interviews
    interview = schedule(admin, data)
    sync_pending()
    call_command('send_messages', stdout=io.StringIO())
    first = row(interview)['starts_at']
    change(admin, data, interview, days=5)
    sync_pending()
    change(admin, data, interview, revision=2, days=9)
    sync_pending()
    assert told(interview, 2) == [] and told(interview, 3) == expected('rescheduled', everyone(data, admin))
    latest = fetch_one("SELECT body FROM email_outbox WHERE interview_id=%s AND interview_revision=3 AND recipient_id IS NULL", (interview['id'],))
    assert day(first) in latest['body']


def test_another_interviewer(setup_interviews, admin, staff, providers):
    data = setup_interviews
    interview = schedule(admin, data)
    sync_pending()
    call_command('send_messages', stdout=io.StringIO())
    stays, leaves, joins = data['panel'][0], data['panel'][1], make_panel(staff)
    same_time(admin, interview, [stays[2], joins[2]])
    sync_pending()
    assert told(interview, 2) == sorted([('scheduled', address(joins[0])), ('cancelled', address(leaves[0]))])
    assert 'Somebody else takes this interview now.' in email(interview, address(leaves[0]), 'cancelled')['body']


def test_cancelling_tells_everybody_who_knew(setup_interviews, admin, providers):
    data = setup_interviews
    interview = schedule(admin, data)
    sync_pending()
    call_command('send_messages', stdout=io.StringIO())
    cancel(admin, interview)
    sync_pending()
    assert told(interview, 2) == expected('cancelled', everyone(data, admin))
    assert 'This interview has been cancelled.' in email(interview, address(data['panel'][0][0]), 'cancelled')['body']
    assert 'Private reason' not in email(interview, 'applicant@example.test', 'cancelled')['body_html']


def test_cancelling_before_anybody_knew_sends_nothing(setup_interviews, admin, providers):
    interview = schedule(admin, setup_interviews)
    cancel(admin, interview)
    sync_pending()
    assert told(interview) == []


def test_job_owner_is_hr_too_and_a_new_owner_causes_no_cancellation(setup_interviews, admin, staff, providers):
    data = setup_interviews
    owner, other = staff(role='hr'), staff(role='hr')
    execute('UPDATE jobs SET hr_owner_id=%s WHERE id=%s', (owner[0].id, data['job']['id']))
    interview = schedule(admin, data)
    sync_pending()
    assert told(interview) == expected('scheduled', [*everyone(data, admin), address(owner[0])])
    call_command('send_messages', stdout=io.StringIO())
    execute('UPDATE jobs SET hr_owner_id=%s WHERE id=%s', (other[0].id, data['job']['id']))
    change(admin, data, interview)
    sync_pending()
    assert (('scheduled', address(other[0])) in told(interview, 2)) and address(owner[0]) not in dict((a, k) for k, a in told(interview, 2))


def test_an_email_does_not_leave_after_the_interview_started(setup_interviews, admin, providers):
    interview = schedule(admin, setup_interviews)
    sync_pending()
    execute("UPDATE email_outbox SET expires_at=now()-interval '1 minute'")
    call_command('send_messages', stdout=io.StringIO())
    assert mail.outbox == [] and fetch_one("SELECT COUNT(*) AS n FROM email_outbox WHERE last_error='expired'")['n'] == 4
    assert all(not e['can_resend'] for e in admin[1].get(BASE + f"interviews/{interview['id']}/").json()['emails'])


def test_refused_address_is_shown_to_hr_and_can_be_sent_again(setup_interviews, admin, staff, providers, monkeypatch):
    from smtplib import SMTPRecipientsRefused
    data = setup_interviews
    interview = schedule(admin, data)
    sync_pending()
    original = mail.EmailMessage.send

    def send(self, *args, **kwargs):
        if self.to == ['applicant@example.test']:
            raise SMTPRecipientsRefused({'applicant@example.test': (550, b'')})
        return original(self, *args, **kwargs)
    monkeypatch.setattr('django.core.mail.EmailMessage.send', send)
    call_command('send_messages', stdout=io.StringIO())
    assert fetch_one("SELECT COUNT(*) AS n FROM notifications WHERE title LIKE 'An interview email could not be delivered: %%'")['n'] == 1
    path = f"interviews/{interview['id']}/"
    failed, = [e for e in admin[1].get(BASE + path).json()['emails'] if e['status'] == 'failed']
    assert (failed['recipient'], failed['error'], failed['can_resend']) == ('Candidate', 'email_address_refused', True)
    assert data['panel'][0][1].get(BASE + path).json()['emails'] == []  # Interviewers do not see who was written to.
    again = f"interviews/{interview['id']}/emails/{failed['id']}/send-again/"
    assert data['panel'][0][1].post(BASE + again).status_code == 403
    monkeypatch.setattr('django.core.mail.EmailMessage.send', original)
    assert admin[1].post(BASE + again).status_code == 200
    assert admin[1].post(BASE + again).status_code == 409
    assert admin[1].post(BASE + f"interviews/{interview['id']}/emails/{uuid4()}/send-again/").status_code == 404
    call_command('send_messages', stdout=io.StringIO())
    assert ['applicant@example.test'] in [m.to for m in mail.outbox]


def test_staging_invites_and_writes_to_testers_only(setup_interviews, admin, providers, settings):
    settings.EMAIL_REDIRECT_TO = ('tester@example.test',)
    interview = schedule(admin, setup_interviews)
    sync_pending()
    event, = providers.events.values()
    assert event['attendees'] == [{'email': 'tester@example.test'}]
    call_command('send_messages', stdout=io.StringIO())
    assert {tuple(m.recipients()) for m in mail.outbox} == {('tester@example.test',)} and all(m.reply_to == [] for m in mail.outbox)
    assert len(told(interview)) == 4


# ---------- the morning reminder ----------

def test_reminder_is_for_the_morning_only(setup_interviews, admin, monkeypatch):
    data = setup_interviews
    data['config']['reminder_time'] = '10:00'
    admin[1].put(BASE + 'settings/interviews/', data['config'], content_type='application/json')
    interview = schedule(admin, data)

    def at(day, hour, minute=0):
        moment = datetime(2026, 12, day, hour, minute, tzinfo=service.LOCAL)
        monkeypatch.setattr(service.timezone, 'now', lambda: moment.astimezone(utc.utc))
        return service.remind_missing()
    # Monday 28 December: the interview ends at 15:00.
    execute("UPDATE interviews SET starts_at='2026-12-28T14:00+05:30',ends_at='2026-12-28T15:00+05:30' WHERE id=%s", (interview['id'],))
    assert at(28, 15, 30) == 0
    assert at(29, 9, 59) == 0
    assert at(29, 10) == 2
    assert at(29, 10, 1) == 0
    assert at(30, 13) == 2  # The server was down at 10:00.
    digest = fetch_all("SELECT * FROM email_outbox WHERE dedupe_key LIKE 'feedback.digest:%%'")[0]
    assert digest['subject'] == 'Interview feedback pending: 1' and 'Synthetic Applicant' in digest['body']
    assert f"https://intranet.example.test/recruitment/interviews/{interview['id']}/feedback" in digest['body']


def test_admins_are_told_once_when_feedback_is_missing_for_their_hours(setup_interviews, admin, staff, monkeypatch):
    execute('UPDATE settings SET feedback_admin_hours=48')
    data = setup_interviews
    other, plain, hr = staff(role='admin'), staff(role='admin'), staff(role='hr')
    execute("DELETE FROM user_permissions WHERE user_id=%s", (plain[0].id,))
    execute("UPDATE users SET role='super_admin' WHERE id=%s", (admin[0].id,))
    interview = schedule(admin, data)

    def ends(moment):
        execute("UPDATE interviews SET starts_at=%s::timestamptz-interval '1 hour',ends_at=%s WHERE id=%s", (moment, moment, interview['id']))

    def at(day, hour, minute=0):
        moment = datetime(2026, 12, day, hour, minute, tzinfo=service.LOCAL)
        monkeypatch.setattr(service.timezone, 'now', lambda: moment.astimezone(utc.utc))
        return service.alert_admins()
    ends('2026-12-28T15:00+05:30')  # Monday
    assert at(30, 14, 59) == 0
    put(admin[1], 'feedback_overdue_admin', html='{{feedback_list}}', subject='Late', is_active=False)
    assert at(30, 15) == 0
    put(admin[1], 'feedback_overdue_admin', html='{{feedback_list}}', subject='Late: {{pending_count}}')
    assert at(30, 15) == 1 and at(30, 15, 1) == at(31, 15) == 0
    alert, = fetch_all("SELECT * FROM email_outbox WHERE dedupe_key LIKE 'feedback.overdue:%%'")
    assert alert['to_email'] == address(admin[0]) and alert['subject'] == 'Late: 1'
    assert address(other[0]) in alert['cc_emails'] and address(plain[0]) not in alert['cc_emails'] and address(hr[0]) not in alert['cc_emails']
    assert 'Synthetic Applicant' in alert['body'] and f"/recruitment/applications/{interview['application_id']}" in alert['body']
    ends('2026-12-31T15:00+05:30')  # Moved afterwards. 48 hours later it is Saturday.
    monkeypatch.setattr(service.timezone, 'now', lambda: datetime(2027, 1, 2, 16, tzinfo=service.LOCAL))
    assert service.alert_admins() == 0
    monkeypatch.setattr(service.timezone, 'now', lambda: datetime(2027, 1, 4, 11, tzinfo=service.LOCAL))
    assert service.alert_admins() == 1


@pytest.mark.parametrize('change', [
    "UPDATE interviews SET feedback_required=false",
    "UPDATE interviews SET status='cancelled'",
    "INSERT INTO feedback_skips(interview_id,asked_by,reason,status,decided_by,decided_at) SELECT id,scheduled_by,'x','approved',scheduled_by,now() FROM interviews",
])
def test_admins_are_not_told_about_feedback_that_is_not_needed(setup_interviews, admin, monkeypatch, change):
    execute("UPDATE users SET role='super_admin' WHERE id=%s", (admin[0].id,))
    interview = schedule(admin, setup_interviews)
    execute("UPDATE interviews SET starts_at='2026-12-21T14:00+05:30',ends_at='2026-12-21T15:00+05:30' WHERE id=%s", (interview['id'],))
    execute(change)
    monkeypatch.setattr(service.timezone, 'now', lambda: datetime(2026, 12, 28, 11, tzinfo=service.LOCAL))
    assert service.alert_admins() == 0


def test_manager_and_hr_owner_are_told_after_their_own_hours(setup_interviews, admin, staff, monkeypatch):
    manager, hr = staff(role='employee'), staff(role='hr')
    person = fetch_one("INSERT INTO employees (user_id,job_title,joined_on) VALUES (%s,'Lead','2020-01-01') RETURNING id",
                       (manager[0].id,))['id']
    execute("UPDATE users SET role='super_admin' WHERE id=%s", (admin[0].id,))
    interview = schedule(admin, setup_interviews)
    execute('UPDATE jobs SET hiring_manager_id=%s,hr_owner_id=%s', (person, hr[0].id))
    execute("UPDATE interviews SET starts_at='2026-12-28T08:00+05:30',ends_at='2026-12-28T09:00+05:30' WHERE id=%s", (interview['id'],))

    def at(day, hour):
        moment = datetime(2026, 12, day, hour, tzinfo=service.LOCAL)
        monkeypatch.setattr(service.timezone, 'now', lambda: moment.astimezone(utc.utc))
        return service.alert_job_owners(), service.alert_admins()

    def sent(level):
        return [r['to_email'] for r in fetch_all('SELECT to_email FROM email_outbox WHERE dedupe_key LIKE %s', (level + ':%',))]
    assert at(28, 20) == (0, 0)  # 11 hours.
    assert at(28, 21) == (1, 0)  # The manager after 12. Nobody set a time for HR.
    assert sent('feedback.manager') == [address(manager[0])] and sent('feedback.hr') == []
    body = fetch_one("SELECT body FROM email_outbox WHERE dedupe_key LIKE 'feedback.manager:%%'")['body']
    assert 'More than 12 hours' in body and '/recruitment/applications/' not in body
    assert at(29, 9) == (0, 1)  # The super admin after 24, and the manager is not told twice.
    execute('UPDATE settings SET feedback_hr_hours=30,feedback_admin_hours=NULL')
    assert at(29, 15) == (1, 0) and sent('feedback.hr') == [address(hr[0])]


def test_only_a_super_admin_sets_when_each_is_told(admin, staff):
    url = BASE + 'settings/recruitment/'
    shown = admin[1].get(url).json()
    assert [shown[f'feedback_{level}_hours'] for level in ('manager', 'hr', 'admin')] == [12, None, 24]

    def patch(client, **values):
        return client.patch(url, values, content_type='application/json')
    assert patch(staff(role='hr')[1], feedback_manager_hours=6).status_code == 403
    changed = patch(admin[1], feedback_manager_hours=None, feedback_hr_hours=36).json()
    assert (changed['feedback_manager_hours'], changed['feedback_hr_hours'], changed['feedback_admin_hours']) == (None, 36, 24)
    assert patch(admin[1], feedback_admin_hours=0).status_code == 422
    assert patch(admin[1], review_hours=None).status_code == 400


# ---------- templates ----------

def draft(key='scheduled_candidate', **changes):
    return {'subject': 'Hello {{candidate_name}}', 'html': '<style>@media(max-width:1px){p{color:red}}</style><p>Hi</p>{{meeting_details}}', **changes}


def put(client, key='scheduled_candidate', **changes):
    return client.put(f'{AUTO}{key}/', draft(**changes), content_type='application/json')


def test_defaults_are_complete_and_pass_their_own_checks(admin):
    listed = admin[1].get(AUTO).json()
    assert len(listed) == 17 == len(EMAILS) and not any(e['is_custom'] for e in listed) and all(e['is_active'] for e in listed)
    for item in listed:
        response = admin[1].post(f"{AUTO}{item['key']}/preview/", {'subject': item['subject'], 'html': item['html']}, content_type='application/json')
        assert response.status_code == 200, (item['key'], response.content)
        assert '{{' not in response.json()['subject'] + response.json()['html']
    allowed = {e['key']: {p['name'] for p in e['placeholders']} for e in listed}
    assert not any({'reason', 'portal_link', 'notice'} & fields for key, fields in allowed.items() if key.endswith('_candidate'))


def test_own_html_is_used_and_the_default_comes_back(setup_interviews, admin, providers):
    data = setup_interviews
    saved = put(admin[1])
    assert saved.status_code == 200 and saved.json()['is_custom']
    interview = schedule(admin, data)
    sync_pending()
    letter = email(interview, 'applicant@example.test')
    assert letter['subject'] == 'Hello Synthetic Applicant' and '@media(max-width:1px){p{color:red}}' in letter['body_html']
    assert letter['body'].startswith('Hi') and 'color' not in letter['body']
    call_command('send_messages', stdout=io.StringIO())
    message = next(m for m in mail.outbox if m.to == ['applicant@example.test']).message()
    assert not [p for p in message.walk() if p.get_content_type() == 'image/png']  # Their design does not use our logo.
    item = saved.json()
    back = put(admin[1], subject=item['default_subject'], html=item['default_html']).json()
    assert not back['is_custom'] and back['html'] == item['default_html']
    assert not [t for t in admin[1].get(BASE + 'email-templates/').json() if t['key'].startswith('auto')]


def test_switched_off_email_is_not_sent_but_the_next_one_is(setup_interviews, admin, providers):
    data = setup_interviews
    assert put(admin[1], 'scheduled_hr', is_active=False).status_code == 200
    interview = schedule(admin, data)
    sync_pending()
    assert address(admin[0]) not in [a for _, a in told(interview)] and len(told(interview)) == 3
    call_command('send_messages', stdout=io.StringIO())
    cancel(admin, interview)
    sync_pending()
    assert ('cancelled', address(admin[0])) in told(interview, 2)


@pytest.mark.parametrize('changes,text', [
    ({'html': '<p>No link</p>'}, 'meeting_details'), ({'html': '{{meeting_link}}<script>x</script>'}, 'script'),
    ({'html': '{{meeting_link}}<p onclick="x">a</p>'}, 'onclick'), ({'html': '{{meeting_link}}<a href=" java\nscript:x">a</a>'}, 'https'),
    ({'html': '{{meeting_link}}<img src="data:image/png;base64,x">'}, 'https'), ({'html': '{{meeting_link}}<img src="http://x.test/a.png">'}, 'https'),
    ({'html': '{{meeting_link}}<form></form>'}, 'form'), ({'html': '{{meeting_link}}{{reason}}'}, 'reason'),
    ({'html': '{{meeting_link}}{{Candidate Name}}'}, 'placeholder'), ({'subject': '{{meeting_details}}'}, 'subject'),
    ({'html': '{{meeting_link}}<meta http-equiv="refresh" content="0">'}, 'themselves'),
])
def test_unsafe_or_private_templates_are_refused(admin, changes, text):
    response = put(admin[1], **changes)
    assert response.status_code == 400 and text in response.json()['detail'], response.content


def test_only_template_editors_and_only_known_emails(admin, staff):
    assert put(staff(role='hr')[1]).status_code == 200  # HR has the access from the start.
    other = staff(role='employee')[1]
    assert other.get(AUTO).status_code == put(other).status_code == 403
    for path in ('preview', 'test'):
        assert other.post(f'{AUTO}scheduled_candidate/{path}/', draft(), content_type='application/json').status_code == 403
    assert put(admin[1], 'unknown').status_code == 404


def test_test_email_goes_only_to_the_person_asking(admin):
    response = admin[1].post(AUTO + 'feedback_interviewer/test/', draft(subject='{{pending_count}}', html='{{feedback_list}}'), content_type='application/json')
    assert response.status_code == 202, response.content
    call_command('send_messages', stdout=io.StringIO())
    message, = mail.outbox
    assert message.recipients() == [response.json()['sent_to']] and message.subject == '[Test] 2' and 'Vikram Rao' in message.body


def test_typed_names_cannot_add_html():
    values = {**sample('scheduled_candidate', 'x'), 'candidate_name': '<img src=x onerror=a>&"', 'reason': None}
    page = fill('{{candidate_name}}\n', '<p title="{{candidate_name}}">{{candidate_name}}</p>{{reason}}', values)
    assert '<img' not in page['body_html'] and '&lt;img' in page['body_html'] and page['body'] == '<img src=x onerror=a>&"'


def test_plain_text_keeps_links_and_lines():
    assert plain_text('<head><title>x</title></head><h1>A</h1><p>b<br/>c</p><table><tr><td>k</td><td>v</td></tr></table>'
                      '<a href="https://x.test/1">Go</a> <a href="https://x.test">https://x.test</a>') == 'A\n\nb\nc\n\nk v\n\nGo: https://x.test/1 https://x.test'


def test_cleanup_removes_the_page_too(setup_interviews, admin, providers):
    interview = schedule(admin, setup_interviews)
    sync_pending()
    execute("UPDATE email_outbox SET status='sent',sent_at=now()-interval '60 days'")
    call_command('redact_outbox', stdout=io.StringIO())
    assert fetch_one('SELECT COUNT(*) AS n FROM email_outbox WHERE body_html IS NOT NULL OR reply_to IS NOT NULL')['n'] == 0
    assert json.dumps(admin[1].get(BASE + f"interviews/{interview['id']}/").json()['emails'])


def test_migration_reverses_and_marks_guests_google_already_invited(setup_interviews, admin, providers):
    data = setup_interviews
    interview = schedule(admin, data)
    sync_pending()
    put(admin[1])
    with connection.cursor() as cursor:
        cursor.execute('SET CONSTRAINTS ALL IMMEDIATE')
    call_command('migrate', 'database_schema', '0032', verbosity=0)
    call_command('migrate', 'database_schema', verbosity=0)
    saved = row(interview)
    guests = json.loads(saved['told']) if isinstance(saved['told'], str) else saved['told']
    assert guests == {'candidate': 'candidate', str(admin[0].id): 'hr', **{str(p[0].id): 'interviewer' for p in data['panel']}}
    assert saved['told_starts_at'] == saved['starts_at']

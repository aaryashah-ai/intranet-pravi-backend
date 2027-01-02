import json
from uuid import uuid4

import pytest
from django.core.management import CommandError, call_command
from django.db import IntegrityError, transaction

from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.security.fields import CANDIDATES
from apps.people.queries import employees
from apps.recruitment.steps import CLOSED, FINISHED, STEPS
from .test_rejection_emails import template  # noqa: F401
from .test_reviews import move, pending, post, reviewers  # noqa: F401
from .test_screening_workflow import hr, shortlisted  # noqa: F401

pytestmark = pytest.mark.django_db
BASE = '/api/v1/recruitment/'
PERSON = {'phone': '9876501234', 'personal_email': 'home@private.test', 'date_of_birth': '1990-02-03',
          'address': '12 Private Road', 'emergency_contact_name': 'Private Contact', 'emergency_contact_phone': '9000011111'}


def dump(*tables):
    return ' '.join(str(fetch_one(f"SELECT coalesce(string_agg(t::text,' '),'') AS text FROM {table} t")['text'])
                    for table in tables)


def log_call(client, application):
    response = post(client, f"applications/{application['id']}/calls/", {'request_id': str(uuid4()), 'outcome': 'connected',
        'recommendation': 'proceed', 'current_pay': 512345, 'expected_pay': 712345,
        'current_pay_variable': 61234, 'expected_pay_variable': 81234, 'other_offers': 'secret offer',
        'reason_for_moving': 'secret reason', 'notes': 'secret notes'})
    assert response.status_code == 200, response.content
    return response.json()


def make_plaintext():
    """Return the stored rows to how they looked before encryption existed."""
    execute("UPDATE candidates SET email='Applicant@Example.test',phone='1234567890',email_enc=NULL,phone_enc=NULL,email_hmac=NULL")
    execute("""UPDATE screening_calls SET current_pay=512345,notes='secret notes',current_pay_enc=NULL,expected_pay_enc=NULL,
        notes_enc=NULL,other_offers_enc=NULL,reason_for_moving_enc=NULL""")
    execute("UPDATE resume_contents SET content='plain resume',content_enc=NULL")
    execute("UPDATE resumes SET content_sha256=encode(sha256('plain resume'),'hex')")


def test_nothing_sensitive_is_stored_in_plaintext(shortlisted, hr, admin):  # noqa: F811
    call = log_call(hr[1], shortlisted)
    assert call['current_pay'] == 512345 and call['notes'] == 'secret notes'
    employee_id = employees.create(admin[0].id, {'job_title': 'Admin', 'meeting_provider': 'zoom', 'joined_on': '2020-01-01', **PERSON})
    stored = dump('candidates', 'screening_calls', 'employees', 'resume_contents', 'audit_events')
    for value in ('applicant@example.test', '1234567890', '512345', '712345', '61234', '81234', 'secret', 'Private', *PERSON.values(), '255044462d'):
        assert value not in stored
    record = employees.get_record(employee_id)
    assert {key: str(record[key]) for key in PERSON} == PERSON
    assert not any(key.endswith(('_enc', '_hmac')) for key in record)


def test_backfill_is_repeatable_and_keeps_every_value(shortlisted, hr, admin, form, client, capsys):  # noqa: F811
    log_call(hr[1], shortlisted)
    make_plaintext()
    employee = fetch_one('SELECT id FROM employees LIMIT 1')['id']
    execute("UPDATE employees SET phone='9876501234',date_of_birth='1990-02-03' WHERE id=%s", (employee,))
    url = f"{BASE}applications/{shortlisted['id']}/"
    before = admin[1].get(url).json()
    assert before['email'] == 'Applicant@Example.test'
    assert admin[1].get(BASE + 'applications/', {'search': 'applicant@example.test'}).json()['total'] == 1
    # A repeat application must find the row even before it has been converted.
    job = fetch_one('SELECT slug FROM jobs WHERE id=%s', (shortlisted['job_id'],))
    assert client.post(f"/api/v1/careers/jobs/{job['slug']}/apply/", form()).status_code == 202
    assert fetch_one('SELECT COUNT(*) AS n FROM candidates')['n'] == 1

    call_command('encrypt_existing_pii', dry_run=True)
    assert 'candidates: 1 need encryption' in capsys.readouterr().out
    assert fetch_one('SELECT email FROM candidates')['email'] is not None
    call_command('encrypt_existing_pii')
    assert 'candidates: 1 encrypted' in capsys.readouterr().out
    call_command('encrypt_existing_pii')
    assert 'candidates: 0 encrypted' in capsys.readouterr().out
    assert admin[1].get(url).json() == before
    assert employees.get_record(employee)['date_of_birth'].isoformat() == '1990-02-03'
    stored = dump('candidates', 'screening_calls', 'employees', 'resume_contents')
    assert not any(value in stored for value in ('Example.test', '1234567890', '512345', 'secret notes', '9876501234', '1990-02-03'))


def test_key_rotation_and_blind_index_rebuild(submit, settings, admin):
    submit()
    old = settings.PII_ENCRYPTION_KEYS
    settings.PII_ENCRYPTION_KEYS = 'v2:YWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWE=,' + old
    with pytest.raises(CommandError, match='older key'):
        call_command('encrypt_existing_pii', verify=True)
    call_command('encrypt_existing_pii')
    settings.PII_ENCRYPTION_KEYS = settings.PII_ENCRYPTION_KEYS.split(',')[0]
    call_command('encrypt_existing_pii', verify=True)
    settings.PII_BLIND_INDEX_KEY = 'YmJiYmJiYmJiYmJiYmJiYmJiYmJiYmJiYmJiYmJiYmI='
    with pytest.raises(CommandError, match='Lookup hash is wrong'):
        call_command('encrypt_existing_pii', verify=True)
    call_command('encrypt_existing_pii', rebuild_blind_index=True)
    assert admin[1].get(BASE + 'applications/', {'search': 'applicant@example.test'}).json()['total'] == 1


def test_changed_resume_is_refused(submit, admin, caplog):
    submit()
    resume = fetch_one('SELECT id FROM resumes')['id']
    url = f'{BASE}resumes/{resume}/content/'
    assert admin[1].get(url).status_code == 200
    execute("UPDATE resume_contents SET content='replaced',content_enc=NULL")
    response = admin[1].get(url)
    assert response.status_code == 500 and b'integrity' in response.content
    assert str(resume) in caplog.text and 'replaced' not in caplog.text
    with pytest.raises(CommandError, match='does not match'):
        call_command('encrypt_existing_pii')


def test_candidate_needs_an_email_unless_anonymized():
    with pytest.raises(IntegrityError), transaction.atomic():
        execute("INSERT INTO candidates (full_name,delete_after) VALUES ('X','2030-01-01')")


def message(key, status, days, sent=False):
    execute(f"""INSERT INTO email_outbox (dedupe_key,channel,to_email,subject,body,data,status,created_at,sent_at,last_error)
        VALUES (%s,'email','person@private.test','Private subject','Private body','{{"name":"Private"}}',%s,
        now()-make_interval(days=>%s),{'now()-make_interval(days=>%s)' if sent else 'NULL'},'Private error')""",
        (key, status, days, *((days,) if sent else ())))


def test_outbox_redaction_limits(capsys):
    for args in (('sent-old', 'sent', 31, True), ('sent-new', 'sent', 29, True), ('failed-old', 'failed', 91),
                 ('failed-new', 'failed', 89), ('queued-old', 'queued', 400)):
        message(*args)
    call_command('redact_outbox', dry_run=True)
    assert 'Would redact 2' in capsys.readouterr().out
    assert fetch_one('SELECT COUNT(*) AS n FROM email_outbox WHERE redacted_at IS NULL')['n'] == 5
    call_command('redact_outbox')
    output = capsys.readouterr()
    assert 'Redacted 2' in output.out and '1 messages have been queued' in output.err
    rows = fetch_all('SELECT * FROM email_outbox WHERE redacted_at IS NOT NULL ORDER BY dedupe_key')
    assert [row['dedupe_key'] for row in rows] == ['failed-old', 'sent-old']
    assert 'rivate' not in json.dumps(rows, default=str)
    call_command('redact_outbox')
    assert 'Redacted 0' in capsys.readouterr().out


@pytest.fixture
def rejected(shortlisted, hr, admin, template):  # noqa: F811
    log_call(hr[1], shortlisted)
    path = f"applications/{shortlisted['id']}/"
    assert move(admin[1], shortlisted, 'screened', 'rejected', reason='Private decision').status_code == 200
    assert post(hr[1], path + 'rejection-email/', {'request_id': str(uuid4()), 'template_id': template['id']}).status_code == 202
    execute("UPDATE reviews SET reason='Private review'")
    execute("UPDATE candidates SET delete_after=current_date-1")
    return shortlisted


def test_anonymization_needs_approval_and_removes_details(rejected, admin, settings, capsys):
    call_command('anonymize_candidates')
    assert '1 candidates are eligible' in capsys.readouterr().out
    with pytest.raises(CommandError, match='HR and legal'):
        call_command('anonymize_candidates', apply=True)
    assert fetch_one('SELECT anonymized_at FROM candidates')['anonymized_at'] is None

    settings.CANDIDATE_ANONYMIZATION_APPROVED = True
    call_command('anonymize_candidates', apply=True)
    assert 'Anonymized 1' in capsys.readouterr().out
    call_command('anonymize_candidates', apply=True)
    assert 'Anonymized 0' in capsys.readouterr().out
    tables = [row['table_name'] for row in fetch_all("""SELECT table_name FROM information_schema.tables
        WHERE table_schema='public' AND table_type='BASE TABLE'
        AND table_name NOT IN ('users','email_templates','jobs','permission_areas')""")]  # Access names say "Private".
    everything = dump(*tables)
    for value in ('Synthetic Applicant', 'applicant@example.test', 'Ahmedabad', 'B.Tech', 'Private', 'resume.pdf',
                  CANDIDATES.lookup('email', 'applicant@example.test')):
        assert value not in everything, value
    assert fetch_one('SELECT COUNT(*) AS n FROM resumes')['n'] == 0
    pay = fetch_one("""SELECT current_pay_enc,expected_pay_enc,current_pay_variable_enc,expected_pay_variable_enc
        FROM screening_calls""")
    assert set(pay.values()) == {None}
    outbox = fetch_one("SELECT * FROM email_outbox WHERE dedupe_key LIKE 'rejection:%%'")
    assert outbox['status'] == 'failed' and outbox['last_error'] == 'candidate_anonymized'
    # Pages that show the application keep working, and dates and stages stay for reporting.
    detail = admin[1].get(f"{BASE}applications/{rejected['id']}/").json()
    assert (detail['full_name'], detail['email'], detail['step']) == ('Removed candidate', None, 'rejected')
    emails = admin[1].get(f"{BASE}applications/{rejected['id']}/emails/").json()['items']
    assert emails[0]['redacted_at'] and emails[0]['body'] == ''
    call_command('verify_audit_chain')
    call_command('encrypt_existing_pii', verify=True)


@pytest.mark.parametrize('step', [step for step in STEPS if step != 'conducted'])
def test_only_finished_candidates_are_eligible(rejected, step, capsys):
    execute('UPDATE applications SET step=%s,round=1,left_step=%s', (step, 'screened' if step in CLOSED else None))
    call_command('anonymize_candidates')
    assert ('1 candidates' if step in FINISHED else '0 candidates') in capsys.readouterr().out


def test_linked_employee_and_future_date_are_not_eligible(rejected, capsys):
    execute('UPDATE employees SET application_id=%s WHERE id=(SELECT id FROM employees LIMIT 1)', (rejected['id'],))
    call_command('anonymize_candidates')
    execute('UPDATE employees SET application_id=NULL')
    execute('UPDATE candidates SET delete_after=current_date')
    call_command('anonymize_candidates')
    assert capsys.readouterr().out.count('0 candidates') == 2


def test_hr_sees_candidates_past_their_review_date(rejected, hr, staff):  # noqa: F811
    path = f'{BASE}retention/'
    assert staff(role='employee', permissions={'reviews.do'})[1].get(path).status_code == 403
    page = hr[1].get(path).json()
    assert page['total'] == 1
    item, = page['items']
    assert (item['full_name'], item['applications']) == ('Synthetic Applicant', 1)
    assert set(item) == {'candidate_id', 'full_name', 'delete_after', 'applications', 'last_applied_at'}
    for _ in range(2):
        call_command('remind_retention_review')
    link = '/recruitment/candidates?stage=not-selected'
    assert [row['link'] for row in fetch_all('SELECT link FROM notifications WHERE link=%s', (link,))] == [link]
    execute('UPDATE candidates SET delete_after=current_date+1')
    assert hr[1].get(path).json() == {'items': [], 'total': 0, 'limit': 50, 'offset': 0}

import io
import json
import zipfile
from uuid import uuid4
from unittest.mock import Mock
import pytest
import requests
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client
from ninja.errors import HttpError

from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.recruitment.services import protection
from apps.recruitment.services.uploads import inspect_resume

pytestmark = pytest.mark.django_db


def test_public_intake_atomic_consent_private_resume(submit, admin, client):
    job, application = submit()
    candidate = fetch_one('SELECT * FROM candidates')
    assert candidate['consent_version'] == 'test-v1'
    assert candidate['consent_at'] is not None
    assert candidate['delete_after'].year == candidate['created_at'].year + 3
    assert application['step'] == 'applied'
    assert fetch_one('SELECT COUNT(*) AS n FROM application_consents')['n'] == 1
    assert fetch_one('SELECT notice_text FROM recruitment_consent_notices')['notice_text'].startswith('Synthetic')
    history = fetch_one('SELECT * FROM stage_events')
    assert history['changed_by'] is None and history['to_stage'] == 'applied'
    audit = fetch_one("SELECT * FROM audit_events WHERE action='applications.received'")
    assert audit['actor_id'] is None
    assert 'applicant@' not in json.dumps(audit['new_value'])
    detail = admin[1].get(f"/api/v1/recruitment/applications/{application['id']}/")
    assert detail.status_code == 200
    row = detail.json()
    assert row['email'] == 'applicant@example.test' and row['consent_version'] == 'test-v1'
    assert 'storage_key' not in json.dumps(row)
    resume_id = row['resumes'][0]['id']
    url = f'/api/v1/recruitment/resumes/{resume_id}/content/'
    assert client.get(url).status_code == 401
    downloaded = admin[1].get(url)
    assert downloaded.status_code == 200
    assert downloaded['Content-Disposition'].startswith('inline;')
    assert downloaded['X-Content-Type-Options'] == 'nosniff'
    assert downloaded['X-Frame-Options'] == 'SAMEORIGIN'
    assert 'no-store' in downloaded['Cache-Control']
    assert b''.join(downloaded.streaming_content).startswith(b'%PDF-')
    assert admin[1].get(url, {'download': 'true'})['Content-Disposition'].startswith('attachment;')
    assert client.get('/media/db/resumes/' + str(application['id'])).status_code == 404


def test_duplicate_same_job_and_existing_profile_not_overwritten(submit, form, client, make_job):
    job, application = submit()
    first = fetch_one('SELECT * FROM candidates')
    response = client.post(f"/api/v1/careers/jobs/{job['slug']}/apply/", form(email='APPLICANT@EXAMPLE.TEST', full_name='Overwrite'))
    assert response.status_code == 202
    assert fetch_one('SELECT COUNT(*) AS n FROM resumes')['n'] == 1
    assert fetch_one('SELECT COUNT(*) AS n FROM applications')['n'] == 1
    another = make_job()
    assert client.post(f"/api/v1/careers/jobs/{another['slug']}/apply/", form(full_name='Overwrite')).status_code == 202
    assert fetch_one('SELECT COUNT(*) AS n FROM candidates')['n'] == 1
    assert fetch_one('SELECT COUNT(*) AS n FROM applications')['n'] == 2
    assert fetch_one('SELECT COUNT(*) AS n FROM application_consents')['n'] == 2
    assert fetch_one('SELECT * FROM candidates') == first


@pytest.mark.parametrize('changes,status', [({'email': 'invalid'}, 400), ({'consent': 'false'}, 422),
    ({'consent_version': 'old'}, 400), ({'experience_years': '-1'}, 422), ({'notice_period_days': '-3'}, 422),
    ({'degree': ''}, 422), ({'step': 'accepted'}, 422), ({'tracking_code': 'forged'}, 404)])
def test_intake_validation(client, make_job, form, bot, changes, status):
    job = make_job()
    response = client.post(f"/api/v1/careers/jobs/{job['slug']}/apply/", form(**changes))
    assert response.status_code == status, response.content
    assert fetch_one('SELECT COUNT(*) AS n FROM candidates')['n'] == 0


@pytest.mark.parametrize('status', ['draft', 'closed', 'on_hold'])
def test_non_open_jobs_refuse_applications(client, make_job, form, bot, status):
    job = make_job(status=status, live=False)
    assert client.post(f"/api/v1/careers/jobs/{job['slug']}/apply/", form()).status_code == 404


def test_mismatched_tracking_closed_channel_and_retired_department(client, make_job, form, bot):
    first, second = make_job(), make_job()
    tracking = fetch_one('SELECT tracking_code FROM job_channels WHERE job_id=%s LIMIT 1', (first['id'],))['tracking_code']
    assert client.post(f"/api/v1/careers/jobs/{second['slug']}/apply/", form(tracking_code=tracking)).status_code == 404
    execute("UPDATE job_channels SET status='closed' WHERE job_id=%s", (first['id'],))
    assert client.post(f"/api/v1/careers/jobs/{first['slug']}/apply/", form()).status_code == 404
    execute('UPDATE departments SET is_active=false WHERE id=%s', (second['department_id'],))
    assert client.post(f"/api/v1/careers/jobs/{second['slug']}/apply/", form()).status_code == 404


def test_audit_failure_rolls_back_file_and_application(client, make_job, form, bot, monkeypatch):
    job = make_job()
    def fail(**kwargs):
        raise RuntimeError('Synthetic audit error')
    monkeypatch.setattr('apps.recruitment.services.intake.record_event', fail)
    with pytest.raises(RuntimeError):
        client.post(f"/api/v1/careers/jobs/{job['slug']}/apply/", form())
    for table in ('candidates', 'applications', 'resumes', 'resume_contents', 'stage_events', 'application_consents'):
        assert fetch_one('SELECT COUNT(*) AS n FROM ' + table)['n'] == 0


def test_consent_notice_and_configuration_fail_closed(client, make_job, form, bot, settings):
    assert client.get('/api/v1/careers/consent/').json()['version'] == 'test-v1'
    job = make_job()
    settings.TURNSTILE_SECRET_KEY = ''
    assert client.get('/api/v1/careers/consent/').status_code == 503
    assert client.post(f"/api/v1/careers/jobs/{job['slug']}/apply/", form()).status_code == 503


def test_consent_text_change_requires_new_version(submit, settings):
    submit()
    settings.RECRUITMENT_CONSENT_TEXT = 'Changed text'
    with pytest.raises(AssertionError, match='503'):
        submit(email='second@example.test')


def test_rate_limit_ignores_spoofed_proxy_headers(client, make_job, form, bot, settings):
    job = make_job()
    settings.RECRUITMENT_INTAKE_PER_MINUTE = 1
    url = f"/api/v1/careers/jobs/{job['slug']}/apply/"
    assert client.post(url, form(), HTTP_X_FORWARDED_FOR='1.1.1.1').status_code == 202
    response = client.post(url, form(), HTTP_X_FORWARDED_FOR='2.2.2.2')
    assert response.status_code == 429 and response['Retry-After'] == '60'
    assert 'no-store' in response['Cache-Control']
    assert client.post(url, form(), REMOTE_ADDR='127.0.0.2').status_code == 202


def test_request_size_limit_before_parsing(client):
    response = client.generic('POST', '/api/v1/careers/jobs/a/apply/', b'x', content_type='multipart/form-data', CONTENT_LENGTH=str(7 * 1024 * 1024))
    assert response.status_code == 413


def test_bot_verification_and_local_replay(monkeypatch):
    provider = Mock()
    provider.json.return_value = {'success': True, 'hostname': 'localhost', 'action': 'recruitment_apply'}
    post = Mock(return_value=provider)
    monkeypatch.setattr(protection.requests, 'post', post)
    protection.verify_bot('unique-test-token')
    assert post.call_args.kwargs['timeout'] == 5
    with pytest.raises(HttpError, match='new token'):
        protection.verify_bot('unique-test-token')
    assert fetch_one('SELECT COUNT(*) AS n FROM recruitment_bot_tokens')['n'] == 1


@pytest.mark.parametrize('result', [{'success': False}, {'success': True, 'hostname': 'evil.test', 'action': 'recruitment_apply'},
    {'success': True, 'hostname': 'localhost', 'action': 'other'}, [], {'success': 'true', 'hostname': 'localhost', 'action': 'recruitment_apply'}])
def test_bot_rejects_invalid_result(monkeypatch, result):
    response = Mock()
    response.json.return_value = result
    monkeypatch.setattr(protection.requests, 'post', Mock(return_value=response))
    with pytest.raises(HttpError, match='Bot verification failed'):
        protection.verify_bot('token')


@pytest.mark.parametrize('error', [requests.Timeout(), ValueError('bad JSON')])
def test_bot_outage_fail_closed(monkeypatch, error):
    monkeypatch.setattr(protection.requests, 'post', Mock(side_effect=error))
    with pytest.raises(HttpError) as exc:
        protection.verify_bot('token')
    assert exc.value.status_code == 503


@pytest.mark.parametrize('name,content', [('fake.pdf', b'%PDF-not-valid%%EOF'), ('fake.doc', b'not-word'),
    ('fake.docx', b'not-zip'), ('resume.exe', b'hello'), ('empty.pdf', b''), ('big.pdf', b'x' * (5 * 1024 * 1024 + 1))])
def test_invalid_resume_type_and_size(name, content):
    with pytest.raises(HttpError):
        inspect_resume(SimpleUploadedFile(name, content))


def docx_file(**changes):
    parts = {'[Content_Types].xml': b'<Types><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
             'word/document.xml': b'<document/>'}
    parts.update(changes)
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w') as archive:
        for name, content in parts.items():
            archive.writestr(name, content)
    return SimpleUploadedFile('resume.docx', stream.getvalue(), content_type='application/pdf')


def test_docx_real_type_not_client_mime():
    name, mime, content = inspect_resume(docx_file())
    assert name == 'resume.docx' and mime.endswith('wordprocessingml.document')


@pytest.mark.parametrize('changes', [{'word/vbaProject.bin': b'bad'}, {'../escape': b'bad'},
    {'[Content_Types].xml': b'<!DOCTYPE foo><Types/>'}, {'[Content_Types].xml': b'<Types/>'}])
def test_docx_rejects_invalid_packages(changes):
    with pytest.raises(HttpError):
        inspect_resume(docx_file(**changes))


def test_cleanup_only_expired_protection_rows():
    execute("INSERT INTO recruitment_bot_tokens VALUES ('old', now()-interval '1 minute'), ('new', now()+interval '1 hour')")
    execute("INSERT INTO recruitment_rate_buckets VALUES ('old', now()-interval '2 hours',1), ('new', now(),1)")
    call_command('prune_recruitment_intake', stdout=io.StringIO())
    assert [r['token_hash'] for r in fetch_all('SELECT token_hash FROM recruitment_bot_tokens')] == ['new']
    assert [r['key_hash'] for r in fetch_all('SELECT key_hash FROM recruitment_rate_buckets')] == ['new']

import io
import zipfile
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.files.uploadhandler import StopUpload
from django.db import DatabaseError, connection, transaction
from django.test import RequestFactory
from django.utils import timezone
from ninja.errors import HttpError
from pypdf import PdfWriter

from apps.common.db.queries import execute, fetch_one
from apps.recruitment.middleware import BoundedUpload, IntakeProtectionMiddleware
from apps.recruitment.services.uploads import inspect_resume

pytestmark = pytest.mark.django_db


def test_upload_handler_stops_large_and_multiple_files():
    request = RequestFactory().post('/')
    handler = BoundedUpload(request)
    handler.new_file('resume', 'a.pdf', 'application/pdf', 5)
    assert handler.receive_data_chunk(b'abc', 0) == b'abc'
    with pytest.raises(StopUpload):
        handler.receive_data_chunk(b'x' * (5 * 1024 * 1024), 3)
    with pytest.raises(StopUpload):
        handler.new_file('another', 'b.pdf', 'application/pdf', 5)


def test_middleware_invalid_request_length():
    request = RequestFactory().post('/api/v1/careers/jobs/test/apply/')
    request.META['CONTENT_LENGTH'] = 'invalid'
    response = IntakeProtectionMiddleware(lambda request: None)(request)
    assert response.status_code == 400


def test_resume_checks_actual_read_length_and_pdf_encryption():
    upload = SimpleUploadedFile('empty.pdf', b'')
    upload.size = 10
    with pytest.raises(HttpError):
        inspect_resume(upload)
    stream = io.BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=10, height=10)
    writer.encrypt('password')
    writer.write(stream)
    with pytest.raises(HttpError):
        inspect_resume(SimpleUploadedFile('encrypted.pdf', stream.getvalue()))


@pytest.mark.parametrize('mode', ['too_many', 'duplicate', 'expanded', 'compression', 'no_document', 'metadata_size', 'bad_xml'])
def test_docx_package_limits(mode):
    stream = io.BytesIO()
    compression = zipfile.ZIP_BZIP2 if mode == 'compression' else zipfile.ZIP_DEFLATED
    with zipfile.ZipFile(stream, 'w', compression=compression) as archive:
        archive.writestr('word/document.xml', b'<document/>')
        archive.writestr('[Content_Types].xml', b'<' if mode == 'bad_xml' else b'x' * (129 * 1024) if mode == 'metadata_size' else b'<Types/>')
        if mode == 'too_many':
            for number in range(1000):
                archive.writestr(f'word/{number}', b'')
        elif mode == 'expanded':
            archive.writestr('word/huge', b'x' * (26 * 1024 * 1024))
        elif mode == 'duplicate':
            with pytest.warns(UserWarning, match='Duplicate'):
                archive.writestr('word/document.xml', b'<document/>')
    if mode == 'no_document':
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, 'w') as archive:
            archive.writestr('some.txt', b'not-word')
    with pytest.raises(HttpError):
        inspect_resume(SimpleUploadedFile('package.docx', stream.getvalue()))


def test_doc_inspection_requires_word_streams_and_header(monkeypatch):
    import olefile
    document = Mock()
    document.__enter__ = Mock(return_value=document)
    document.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(olefile, 'OleFileIO', Mock(return_value=document))
    document.exists.return_value = False
    with pytest.raises(HttpError):
        inspect_resume(SimpleUploadedFile('test.doc', b'synthetic-container'))
    document.exists.return_value = True
    document.openstream.return_value.read.return_value = b'bad'
    with pytest.raises(HttpError):
        inspect_resume(SimpleUploadedFile('test.doc', b'synthetic-container'))
    document.openstream.return_value.read.return_value = b'\xec\xa5'
    assert inspect_resume(SimpleUploadedFile('test.doc', b'synthetic-container'))[1] == 'application/msword'


def test_leap_day_retention(submit, monkeypatch):
    from datetime import datetime, timezone as tz
    monkeypatch.setattr('apps.recruitment.services.intake.timezone.now', lambda: datetime(2024, 2, 29, 12, tzinfo=tz.utc))
    submit()
    assert str(fetch_one('SELECT delete_after FROM candidates')['delete_after']) == '2027-02-28'


def test_retention_cascade_includes_private_bytes(submit):
    _, application = submit()
    execute('DELETE FROM candidates WHERE id=%s', (application['candidate_id'],))
    for table in ('applications', 'resumes', 'resume_contents', 'application_consents', 'stage_events'):
        assert fetch_one('SELECT COUNT(*) AS n FROM ' + table)['n'] == 0
    # Permanent audit has no candidate PII and remains.
    assert fetch_one("SELECT COUNT(*) AS n FROM audit_events WHERE action='applications.received'")['n'] == 1


def test_migration_reverse_reapply_and_anonymous_history_guard():
    schema = 'intake_migration_' + uuid4().hex
    schema_dir = Path(__file__).resolve().parents[2] / 'common' / 'db' / 'schema'
    with connection.cursor() as cursor:
        cursor.execute(f'CREATE SCHEMA "{schema}"')
        cursor.execute(f'SET LOCAL search_path TO "{schema}", public')
        for script in ('0001_initial.sql', '0002_departments_and_audit.sql', '0003_google_auth.sql', '0004_recruitment_intake.sql'):
            cursor.execute((schema_dir / script).read_text(encoding='utf-8'))
        cursor.execute((schema_dir / '0004_recruitment_intake_down.sql').read_text(encoding='utf-8'))
        cursor.execute((schema_dir / '0004_recruitment_intake.sql').read_text(encoding='utf-8'))
        execute("INSERT INTO audit_events (actor_id,action,entity,entity_id) VALUES (NULL,'applications.received','applications','synthetic')")
        with pytest.raises(DatabaseError, match='Anonymous history'), transaction.atomic():
            cursor.execute((schema_dir / '0004_recruitment_intake_down.sql').read_text(encoding='utf-8'))
        assert fetch_one('SELECT COUNT(*) AS n FROM audit_events')['n'] == 1
        cursor.execute('SET LOCAL search_path TO public')


def test_valid_hiring_manager_noop_updates_and_bad_url(staff, admin, make_job):
    user, _ = staff(role='employee', permissions={'reviews.do'})
    employee_id = fetch_one("INSERT INTO employees (user_id,job_title,joined_on) VALUES (%s,'Engineer','2020-01-01') RETURNING id", (user.id,))['id']
    job = make_job()
    url = f"/api/v1/recruitment/jobs/{job['id']}/"
    client = admin[1]
    assert client.patch(url, {'hiring_manager_id': str(employee_id)}, content_type='application/json').status_code == 200
    count = fetch_one('SELECT COUNT(*) AS n FROM audit_events')['n']
    assert client.patch(url, {}, content_type='application/json').status_code == 200
    assert fetch_one('SELECT COUNT(*) AS n FROM audit_events')['n'] == count
    assert client.patch(url + 'channels/linkedin/', {'posting_url': 'https://['}, content_type='application/json').status_code == 400

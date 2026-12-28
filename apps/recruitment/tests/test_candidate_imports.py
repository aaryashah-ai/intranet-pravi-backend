import io
import json
import zipfile
from uuid import uuid4
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from openpyxl import Workbook
from apps.common.db.queries import execute, fetch_all, fetch_one

pytestmark = pytest.mark.django_db
URL = '/api/v1/recruitment/imports/'


def csv_file(text='full_name,email,experience_years\nSynthetic One,one@example.test,2.5\nSynthetic Two,two@example.test,0\n'):
    return SimpleUploadedFile('candidates.csv', text.encode('utf-8'), content_type='text/csv')


def upload(client, job, file=None, **changes):
    return client.post(URL, {'job_id':job['id'],'request_id':str(uuid4()),'dry_run':'false','file':file or csv_file(),**changes})


def test_csv_preview_import_and_retries_leave_consent_empty(admin, make_job):
    job = make_job()
    client = admin[1]
    preview = upload(client, job, dry_run='true')
    assert preview.status_code == 200, preview.content
    assert preview.json()['imported'] == 0
    assert [row['status'] for row in preview.json()['rows']] == ['ready','ready']
    assert fetch_one('SELECT COUNT(*) AS n FROM candidates')['n'] == 0
    request_id = str(uuid4())
    response = upload(client, job, request_id=request_id)
    assert response.status_code == 200 and response.json()['imported'] == 2
    assert upload(client, job, request_id=request_id).json() == response.json()
    candidates = fetch_all('SELECT * FROM candidates')
    assert len(candidates) == 2
    assert all(row['consent_at'] is None and row['consent_version'] is None for row in candidates)
    assert fetch_one('SELECT COUNT(*) AS n FROM application_consents')['n'] == 0
    assert fetch_one("SELECT COUNT(*) AS n FROM applications WHERE stage='on_hold' AND channel='import'")['n'] == 2
    assert fetch_one('SELECT COUNT(*) AS n FROM reviews')['n'] == 0
    assert 'example.test' not in json.dumps(fetch_all('SELECT result FROM recruitment_commands'))
    changed = upload(client, job, csv_file('full_name,email\nNew,new@example.test\n'), request_id=request_id)
    assert changed.status_code == 409


def test_duplicate_email_and_invalid_rows_are_reported(admin, make_job):
    job = make_job()
    text = 'full_name,email,experience_years\nOne,one@example.test,1\nCopy,ONE@EXAMPLE.TEST,2\nBad,invalid,2\nNegative,bad@example.test,-1\nToo,few\n'
    response = upload(admin[1], job, csv_file(text))
    assert response.status_code == 200, response.content
    assert [row['status'] for row in response.json()['rows']] == ['imported','duplicate','invalid','invalid','invalid']
    assert response.json()['rows'][1]['email'] == 'one@example.test'
    assert upload(admin[1], job, csv_file('full_name,email\nExists,one@example.test\n')).json()['rows'][0]['status'] == 'duplicate'
    assert fetch_one('SELECT COUNT(*) AS n FROM candidates')['n'] == 1


def xlsx_file(rows, extra_sheet=False):
    book = Workbook()
    sheet = book.active
    for row in rows:
        sheet.append(row)
    if extra_sheet:
        book.create_sheet('Extra')
    stream = io.BytesIO()
    book.save(stream)
    book.close()
    return SimpleUploadedFile('candidates.xlsx', stream.getvalue())


def test_xlsx_import_with_optional_blank_cells(admin, make_job):
    file = xlsx_file([['full_name','email','phone','experience_years'],['Synthetic','synthetic@example.test',None,2.5]])
    response = upload(admin[1], make_job(), file)
    assert response.status_code == 200, response.content
    assert response.json()['imported'] == 1
    assert fetch_one('SELECT phone FROM candidates')['phone'] is None


@pytest.mark.parametrize('text', ['', 'name,email\nOne,one@example.test\n', 'full_name,email,email\nOne,a@b.test,c@d.test\n',
    'full_name,email,consent_at\nOne,a@b.test,2020-01-01\n','full_name,email\n', 'full_name,email\n'+('One,one@example.test\n'*501)])
def test_invalid_csv_headers_and_limits(admin, make_job, text):
    response = upload(admin[1], make_job(), csv_file(text))
    assert response.status_code == 400, response.content


@pytest.mark.parametrize('file', [SimpleUploadedFile('a.xls', b'fake'), SimpleUploadedFile('a.xlsx', b'not-a-zip'),
    SimpleUploadedFile('a.csv', b'\xff\xfe'), SimpleUploadedFile('a.csv', b'x'*(2*1024*1024+1))])
def test_wrong_file_types_and_size(admin, make_job, file):
    assert upload(admin[1], make_job(), file).status_code == 400


def test_xlsx_formulas_multiple_sheets_and_row_limits(admin, make_job):
    job = make_job()
    rows = [['full_name','email'],['=HYPERLINK("https://example.test")','synthetic@example.test']]
    assert upload(admin[1], job, xlsx_file(rows)).status_code == 400
    assert upload(admin[1], job, xlsx_file([['full_name','email']], extra_sheet=True)).status_code == 400
    assert upload(admin[1], job, xlsx_file([['full_name','email']]+[['One','one@example.test']]*501)).status_code == 400


def test_import_authorization_csrf_and_unknown_fields(staff, admin, make_job):
    job = make_job()
    _, outsider = staff(role='employee', permissions=set())
    assert upload(outsider, job).status_code == 403
    _, csrf_client = staff(role='hr', csrf=True)
    assert upload(csrf_client, job).status_code == 403
    assert upload(admin[1], job, actor_id=str(admin[0].id)).status_code == 422


def test_import_transaction_rolls_back_all_rows(admin, make_job, monkeypatch):
    job = make_job()
    count = 0
    from apps.recruitment.services import imports
    original = imports.record_event
    def fail_second(**kwargs):
        nonlocal count
        count += 1
        if count == 2:
            raise RuntimeError('Synthetic audit failure')
        return original(**kwargs)
    monkeypatch.setattr(imports, 'record_event', fail_second)
    with pytest.raises(RuntimeError):
        upload(admin[1], job)
    assert fetch_one('SELECT COUNT(*) AS n FROM candidates')['n'] == 0
    assert fetch_one('SELECT COUNT(*) AS n FROM applications')['n'] == 0
    assert fetch_one('SELECT COUNT(*) AS n FROM recruitment_commands')['n'] == 0


def test_corrupt_xml_and_unsupported_zip_are_rejected(admin, make_job):
    job = make_job()
    source = xlsx_file([['full_name','email'],['Synthetic','synthetic@example.test']]).read()
    stream = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(source)) as original, zipfile.ZipFile(stream,'w') as modified:
        for entry in original.infolist():
            modified.writestr(entry.filename,b'<workbook' if entry.filename == 'xl/workbook.xml' else original.read(entry.filename))
    assert upload(admin[1],job,SimpleUploadedFile('corrupt.xlsx',stream.getvalue())).status_code == 400
    stream = io.BytesIO()
    with zipfile.ZipFile(stream,'w',compression=zipfile.ZIP_BZIP2) as archive:
        archive.writestr('xl/workbook.xml',b'<workbook/>')
    assert upload(admin[1],job,SimpleUploadedFile('unsupported.xlsx',stream.getvalue())).status_code == 400


def test_null_character_is_reported_as_invalid_row(admin, make_job):
    response = upload(admin[1],make_job(),csv_file('full_name,email\nBad\x00Name,bad@example.test\n'))
    assert response.status_code == 200 and response.json()['rows'][0]['status'] == 'invalid'
    assert fetch_one('SELECT COUNT(*) AS n FROM candidates')['n'] == 0

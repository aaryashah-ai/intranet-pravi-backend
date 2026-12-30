"""Leave for half a day, a team member's leave history, and supporting documents."""
from datetime import timedelta
from decimal import Decimal
import io

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from pypdf import PdfWriter

from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.security import backfill
from apps.hrms.queries import employees as employee_queries
from apps.hrms.services import approvals, calendar, ledger, requests
from apps.hrms.services.leave_rules import today_ist
from .test_phase3_db import _next_weekday
from .test_protections import API, admin, ask, browser, people, refused, send  # noqa: F401

pytestmark = pytest.mark.django_db
PNG = b'\x89PNG\r\n\x1a\n' + b'private-diagnosis' + b'\x00\x00\x00\x00IEND\xaeB`\x82'
JPG = b'\xff\xd8\xff\xe0' + b'x' * 20 + b'\xff\xd9'


def pdf(password=None):
    writer, out = PdfWriter(), io.BytesIO()
    writer.add_blank_page(100, 100)
    if password:
        writer.encrypt(password)
    writer.write(out)
    return out.getvalue()


@pytest.fixture
def day():
    return _next_weekday(today_ist() + timedelta(days=14))


def half(people, day, part='first_half', person='employee'):  # noqa: F811
    return requests.submit_leave_request(people[person], from_day=day, to_day=day, day_part=part, reason='Private medical reason')


def upload(people, request_id, person='employee', name='note.png', content=PNG):  # noqa: F811
    return browser(people[person]).post(f'{API}leave/requests/{request_id}/documents', {'file': SimpleUploadedFile(name, content)})


def get(people, person, path):  # noqa: F811
    return browser(people[person]).get(API + path)


# Half days

def test_half_a_day_uses_half_a_day_of_the_balance(people, day):  # noqa: F811
    preview = send(people['employee'], 'leave/calculate-days', from_day=day, to_day=day, day_part='second_half')
    assert Decimal(preview.json()['working_days']) == Decimal('0.5')
    response = send(people['employee'], 'leave/requests', from_day=day, to_day=day, day_part='second_half', reason='Bank')
    created = response.json()
    assert (response.status_code, created['day_part'], Decimal(created['days'])) == (201, 'second_half', Decimal('0.5'))
    assert ledger.get_balance_summary(people['employee'])['remaining_after_pending'] == Decimal('9.5')
    approvals.approve_leave_request(people['manager'], request_id=created['id'])
    assert ledger.get_balance_summary(people['employee'])['available_balance'] == Decimal('9.5')
    requests.cancel_leave_request(people['employee'], request_id=created['id'])
    assert ledger.get_balance_summary(people['employee'])['available_balance'] == Decimal(10)


def test_half_a_day_is_for_one_working_day(people, day):  # noqa: F811
    after = day + timedelta(days=1)
    for path, extra in (('leave/calculate-days', {}), ('leave/requests', {'reason': 'x'})):
        assert send(people['employee'], path, from_day=day, to_day=after, day_part='first_half', **extra).status_code == 400
        assert send(people['employee'], path, from_day=day, to_day=day, day_part='morning', **extra).status_code == 422
    refused(400, half, people, day + timedelta(days=(5 - day.weekday()) % 7))  # A Saturday.
    with pytest.raises(IntegrityError), transaction.atomic():
        execute("""INSERT INTO leave_requests (employee_id,from_day,to_day,day_part,days,reason,approver_id)
            VALUES (%s,%s,%s,'first_half',1,'x',%s)""", (people['ids']['employee'], day, day, people['ids']['manager']))


def test_only_the_other_half_of_a_day_can_be_added(people, day):  # noqa: F811
    half(people, day)
    refused(409, half, people, day)
    refused(409, requests.submit_leave_request, people['employee'], from_day=day, to_day=day, reason='x')
    half(people, day, 'second_half')
    refused(409, half, people, day, 'second_half')
    full = day + timedelta(days=7)
    requests.submit_leave_request(people['employee'], from_day=full, to_day=full, reason='x')
    refused(409, half, people, full)


def test_messages_and_the_calendar_name_the_half(people, day):  # noqa: F811
    created = half(people, day)
    mail = fetch_one("SELECT subject,body FROM email_outbox WHERE channel='email' AND to_email='manager@example.test'")
    assert mail == {'subject': f'Leave approval needed: employee ({day}, first half)',
                    'body': f'employee requested half a day of leave for {day}, first half.'}
    row, = calendar.get_calendar_feed(people['manager'], from_day=day, to_day=day)['leaves']
    assert (row['id'], row['day_part'], row['days']) == (created['id'], 'first_half', Decimal('0.5'))


def test_an_approver_away_for_half_a_day_is_still_there(people):  # noqa: F811
    today = _next_weekday(today_ist())
    away = lambda: employee_queries.is_manager_away_on_date(people['ids']['manager'], today)  # noqa: E731
    for part, expected in (('first_half', False), ('second_half', True)):  # Both halves are a whole day.
        execute("""INSERT INTO leave_requests (employee_id,from_day,to_day,day_part,days,reason,status,approver_id,decided_by,decided_at)
            VALUES (%s,%s,%s,%s,0.5,'x','approved',%s,%s,now())""",
                (people['ids']['manager'], today, today, part, people['ids']['hr'], people['hr'].id))
        assert away() is expected


@pytest.mark.parametrize('parts,shown,back_today', [
    (['first_half'], 'first_half', True), (['second_half'], 'second_half', False), (['first_half', 'second_half'], 'full', False)])
def test_team_today_says_which_half(people, parts, shown, back_today):  # noqa: F811
    for part in parts:
        execute("""INSERT INTO leave_requests (employee_id,from_day,to_day,day_part,days,reason,status,approver_id,decided_by,decided_at)
            VALUES (%s,%s,%s,%s,0.5,'x','approved',%s,%s,now())""",
                (people['ids']['employee'], today_ist(), today_ist(), part, people['ids']['manager'], people['manager'].id))
    team = get(people, 'manager', 'leave/team-today').json()
    person = next(row for row in team['people'] if row['employee_name'] == 'employee')
    assert (person['away'], person['day_part'], person['returns_on'] == str(today_ist())) == (True, shown, back_today)


# History of one team member

def test_manager_reads_the_whole_history_of_their_own_people(people):  # noqa: F811
    waiting, approved, rejected, withdrawn = (ask(people, offset=14 + 7 * n) for n in range(4))
    approvals.approve_leave_request(people['manager'], request_id=approved)
    approvals.reject_leave_request(people['manager'], request_id=rejected, decision_note='Busy week')
    requests.cancel_leave_request(people['employee'], request_id=withdrawn)
    path = f"leave/requests?scope=team&employee_id={people['ids']['employee']}"
    for person in ('manager', 'hr'):
        rows = get(people, person, path).json()
        assert {row['id']: row['status'] for row in rows} == {
            str(waiting): 'pending', str(approved): 'approved', str(rejected): 'rejected', str(withdrawn): 'cancelled'}
        assert 'Private medical reason' not in str(rows) and 'Busy week' not in str(rows)
        assert {row['decided_by_name'] for row in rows} == {None, 'manager'}
    for person in ('employee', 'other', 'new_manager'):
        assert get(people, person, path).json() == []
    assert get(people, 'manager', 'leave/requests?scope=team').json() == get(people, 'manager', path).json()
    assert get(people, 'manager', path.replace('team', 'mine')).status_code == 400
    assert get(people, 'manager', path.replace('team', 'all')).status_code == 403


# Documents

def test_only_the_people_involved_can_open_a_document(people, admin):  # noqa: F811
    request_id = ask(people, cc_employee_ids=[people['ids']['other']])
    response = upload(people, request_id)
    document = response.json()
    assert (response.status_code, document['file_name'], document['mime_type'], document['size_bytes']) == (
        201, 'note.png', 'image/png', len(PNG))
    path = f"leave/documents/{document['id']}/content"
    for person in ('employee', 'manager', 'hr'):
        answer = get(people, person, path)
        assert (answer.status_code, b''.join(answer.streaming_content)) == (200, PNG)
        assert answer['Content-Security-Policy'].startswith('sandbox') and 'attachment' not in answer['Content-Disposition']
        assert [row['id'] for row in get(people, person, f'leave/requests/{request_id}').json()['documents']] == [document['id']]
    assert get(people, 'manager', path + '?download=true')['Content-Disposition'].startswith('attachment')
    for person in ('other', 'new_manager'):  # "other" is copied in, and sees the request without its documents.
        assert get(people, person, path).status_code == 404
    assert get(people, 'other', f'leave/requests/{request_id}').json()['documents'] == []
    day = fetch_one('SELECT from_day FROM leave_requests')['from_day']
    row, = get(people, 'manager', f'leave/calendar?from_day={day}&to_day={day}').json()['leaves']
    assert [d['id'] for d in row['documents']] == [document['id']]
    for listing in ('leave/approvals', 'leave/requests?scope=team'):
        row, = get(people, 'manager', listing).json()
        assert [d['file_name'] for d in row['documents']] == ['note.png']


def test_manager_still_sees_a_request_that_moved_to_hr(people):  # noqa: F811
    request_id = ask(people)
    document = upload(people, request_id).json()
    execute('UPDATE leave_requests SET approver_id=%s, escalated_at=now() WHERE id=%s', (people['ids']['hr'], request_id))
    assert get(people, 'manager', f"leave/documents/{document['id']}/content").status_code == 200
    assert get(people, 'manager', f'leave/requests/{request_id}').json()['reason'] == 'Private medical reason'
    refused(403, approvals.approve_leave_request, people['manager'], request_id=request_id)


def test_only_the_applicant_adds_documents_to_open_leave(people):  # noqa: F811
    request_id = ask(people)
    for person in ('manager', 'hr', 'other'):
        assert upload(people, request_id, person).status_code == 403
    approvals.approve_leave_request(people['manager'], request_id=request_id)
    assert upload(people, request_id).status_code == 201  # Certificates often come later.
    for _ in range(4):
        assert upload(people, request_id).status_code == 201
    assert upload(people, request_id).status_code == 409  # Five at most.
    requests.cancel_leave_request(people['employee'], request_id=request_id)
    assert upload(people, request_id).status_code == 409


@pytest.mark.parametrize('name,content,status', [
    ('a.pdf', pdf(), 201), ('a.JPG', JPG, 201), ('a.jpeg', JPG, 201), ('a.png', PNG, 201),
    ('a.pdf', pdf('secret'), 400), ('a.pdf', PNG, 400), ('a.png', JPG, 400), ('a.jpg', b'<script>', 400),
    ('a.svg', b'<svg/>', 400), ('a.html', b'<p>', 400), ('a', PNG, 400), ('a.png', b'', 400)])
def test_file_types(people, name, content, status):  # noqa: F811
    assert upload(people, ask(people), name=name, content=content).status_code == status


def test_a_file_that_is_too_large_is_refused(people):  # noqa: F811
    request_id = ask(people)
    assert upload(people, request_id, content=PNG + b'x' * (5 * 1024 * 1024)).status_code in (400, 422)
    assert upload(people, request_id, content=PNG + b'x' * (7 * 1024 * 1024)).status_code == 413
    assert fetch_all('SELECT id FROM leave_documents') == []


def test_names_are_made_safe(people):  # noqa: F811
    assert upload(people, ask(people), name='x' * 200 + '".png').json()['file_name'] == 'x' * 150 + '.png'


def test_documents_are_encrypted_and_opening_them_is_recorded(people, settings):  # noqa: F811
    document = upload(people, ask(people), name='diagnosis.png').json()
    assert b'private-diagnosis' not in bytes(fetch_one('SELECT content_enc FROM leave_documents')['content_enc'])
    path = f"leave/documents/{document['id']}/content"
    get(people, 'employee', path)
    get(people, 'manager', path)
    events = fetch_all("SELECT actor_id,action,new_value::text AS value FROM audit_events WHERE entity='leave_documents' ORDER BY chain_seq")
    assert [(row['actor_id'], row['action']) for row in events] == [
        (people['employee'].id, 'leave_document.added'), (people['manager'].id, 'leave_document.opened')]
    assert 'diagnosis' not in str(events)

    old = settings.PII_ENCRYPTION_KEYS
    settings.PII_ENCRYPTION_KEYS = 'v9:' + 'QUFB' * 10 + 'QUE=,' + old
    assert backfill.pending()['leave_documents'] == 1
    assert backfill.encrypt_all()['leave_documents'] == 1
    assert (backfill.pending()['leave_documents'], backfill.verify_all()['leave_documents']) == (0, 1)
    assert b''.join(get(people, 'manager', path).streaming_content) == PNG
    execute("UPDATE leave_documents SET content_sha256='changed'")
    assert get(people, 'manager', path).status_code == 500

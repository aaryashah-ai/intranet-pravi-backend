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
from .test_protections import API, admin, ask, browser, people, refused, send, withdraw  # noqa: F401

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


def apply(people, *files, offset=14, **values):  # noqa: F811
    """Send a request with documents. Each file is a name and its content."""
    day = _next_weekday(today_ist() + timedelta(days=offset))
    return browser(people['employee']).post(f'{API}leave/requests/with-documents', {
        'from_day': day, 'to_day': day, 'reason': 'Private medical reason',
        'files': [SimpleUploadedFile(name, content) for name, content in files], **values})


def with_document(people, **values):  # noqa: F811
    """The IDs of a new request and of its document."""
    created = apply(people, ('note.png', PNG), **values).json()
    return created['id'], created['documents'][0]['id']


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
    withdraw(people, created['id'])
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
    assert mail == {'subject': f'Leave approval needed: employee ({day.day} {day:%b %Y}, first half)',
                    'body': f'employee requested half a day of leave for {day.day} {day:%b %Y}, first half.'}
    row, = calendar.get_calendar_feed(people['manager'], from_day=day, to_day=day)['leaves']
    assert (row['id'], row['day_part'], row['days']) == (created['id'], 'first_half', Decimal('0.5'))


# Longer leave that starts or ends at midday

@pytest.fixture
def monday(day):
    return day + timedelta(days=(7 - day.weekday()) % 7)


def longer(people, first, last, person='employee', **halves):  # noqa: F811
    return requests.submit_leave_request(people[person], from_day=first, to_day=last, reason='Private medical reason', **halves)


@pytest.mark.parametrize('halves,days', [
    ({}, 4), ({'starts_midday': True}, '3.5'), ({'ends_midday': True}, '3.5'), ({'starts_midday': True, 'ends_midday': True}, 3)])
def test_longer_leave_can_start_and_end_at_midday(people, monday, halves, days):  # noqa: F811
    values = {'from_day': monday, 'to_day': monday + timedelta(days=3), **halves}
    assert Decimal(send(people['employee'], 'leave/calculate-days', **values).json()['working_days']) == Decimal(days)
    created = send(people['employee'], 'leave/requests', reason='x', **values).json()
    assert (Decimal(created['days']), created['day_part']) == (Decimal(days), 'full')
    assert (created['starts_midday'], created['ends_midday']) == (halves.get('starts_midday', False), halves.get('ends_midday', False))
    approvals.approve_leave_request(people['manager'], request_id=created['id'])
    assert ledger.get_balance_summary(people['employee'])['available_balance'] == 10 - Decimal(days)
    withdraw(people, created['id'])
    assert ledger.get_balance_summary(people['employee'])['available_balance'] == 10


def test_longer_leave_with_documents_keeps_its_halves(people, monday):  # noqa: F811
    created = apply(people, ('note.png', PNG), from_day=monday, to_day=monday + timedelta(days=1), starts_midday='true').json()
    assert (created['starts_midday'], created['ends_midday'], Decimal(created['days'])) == (True, False, Decimal('1.5'))


def test_midday_needs_more_than_one_day_and_a_working_day(people, monday):  # noqa: F811
    for path, extra in (('leave/calculate-days', {}), ('leave/requests', {'reason': 'x'})):
        for field in ('starts_midday', 'ends_midday'):
            assert send(people['employee'], path, from_day=monday, to_day=monday, **{field: True}, **extra).status_code == 400
    created = longer(people, monday - timedelta(days=1), monday + timedelta(days=1), starts_midday=True, ends_midday=True)
    assert (created['starts_midday'], created['ends_midday'], created['days']) == (False, True, Decimal('1.5'))  # A Sunday.
    with pytest.raises(IntegrityError), transaction.atomic():
        execute('UPDATE leave_requests SET to_day=from_day WHERE id=%s', (created['id'],))


def test_the_free_half_of_the_first_and_last_day_can_be_used(people, monday):  # noqa: F811
    tuesday, thursday = monday + timedelta(days=1), monday + timedelta(days=3)
    longer(people, tuesday, thursday, starts_midday=True, ends_midday=True)
    for part, day in (('second_half', tuesday), ('first_half', thursday), ('first_half', tuesday + timedelta(days=1))):
        refused(409, half, people, day, part)
    refused(409, longer, people, monday, tuesday)
    refused(409, longer, people, thursday, thursday + timedelta(days=1))
    longer(people, monday, tuesday, ends_midday=True)
    half(people, thursday, 'second_half')
    refused(409, half, people, tuesday, 'first_half')


def test_approving_part_keeps_only_the_halves_in_it(people, monday):  # noqa: F811
    def part(first, last):
        request_id = longer(people, monday, monday + timedelta(days=3), starts_midday=True, ends_midday=True)['id']
        chosen = {'from_day': monday + timedelta(days=first), 'to_day': monday + timedelta(days=last)}
        counted = approvals.preview_part(people['manager'], request_id=request_id, **chosen)['working_days']
        approved = approvals.approve_leave_request(people['manager'], request_id=request_id, decision_note='x', **chosen)
        withdraw(people, request_id)
        assert counted == approved['days']
        return approved['days'], approved['day_part'], approved['starts_midday'], approved['ends_midday']
    assert part(0, 1) == (Decimal('1.5'), 'full', True, False)
    assert part(1, 2) == (2, 'full', False, False)
    assert part(0, 0) == (Decimal('0.5'), 'second_half', False, False)
    assert part(3, 3) == (Decimal('0.5'), 'first_half', False, False)
    assert ledger.get_balance_summary(people['employee'])['available_balance'] == 10


def test_messages_and_the_calendar_say_which_days_are_half(people, monday):  # noqa: F811
    last = monday + timedelta(days=2)
    longer(people, monday, last, starts_midday=True, ends_midday=True)
    body = fetch_one("SELECT body FROM email_outbox WHERE channel='email' AND to_email='manager@example.test'")['body']
    assert body == (f'employee requested 2 working days of leave for {monday.day} {monday:%b %Y} (second half)'
                    f' to {last.day} {last:%b %Y} (first half).')
    row, = calendar.get_calendar_feed(people['manager'], from_day=monday, to_day=monday)['leaves']
    assert (row['day_part'], row['starts_midday'], row['ends_midday']) == ('full', True, True)


@pytest.mark.parametrize('first,last,halves,shown', [
    (0, 2, {'starts_midday': True}, 'second_half'), (-2, 0, {'ends_midday': True}, 'first_half'), (0, 2, {'ends_midday': True}, 'full')])
def test_team_today_and_approvers_know_the_half_of_longer_leave(people, first, last, halves, shown):  # noqa: F811
    today = today_ist()
    for person in ('employee', 'manager'):
        execute('''INSERT INTO leave_requests (employee_id,from_day,to_day,starts_midday,ends_midday,days,reason,status,approver_id,decided_by,decided_at)
            VALUES (%s,%s,%s,%s,%s,2,'x','approved',%s,%s,now())''',
                (people['ids'][person], today + timedelta(days=first), today + timedelta(days=last),
                 halves.get('starts_midday', False), halves.get('ends_midday', False), people['ids']['hr'], people['hr'].id))
    person = next(row for row in get(people, 'manager', 'leave/team-today').json()['people'] if row['employee_name'] == 'employee')
    assert (person['away'], person['day_part'], person['returns_on'] == str(today)) == (True, shown, shown == 'first_half')
    assert employee_queries.is_manager_away_on_date(people['ids']['manager'], today) is (shown == 'full')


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
    response = apply(people, ('note.png', PNG), cc_employee_ids=[people['ids']['other']])
    request_id, document = response.json()['id'], response.json()['documents'][0]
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
    request_id, document_id = with_document(people)
    execute('UPDATE leave_requests SET approver_id=%s, escalated_at=now() WHERE id=%s', (people['ids']['hr'], request_id))
    assert get(people, 'manager', f"leave/documents/{document_id}/content").status_code == 200
    assert get(people, 'manager', f'leave/requests/{request_id}').json()['reason'] == 'Private medical reason'
    refused(403, approvals.approve_leave_request, people['manager'], request_id=request_id)


def test_nobody_adds_a_document_after_the_request_was_sent(people):  # noqa: F811
    request_id = ask(people)
    later = {'file': SimpleUploadedFile('note.png', PNG)}
    for person in ('employee', 'manager', 'hr'):
        for path in (f'leave/requests/{request_id}/documents', f'leave/requests/{request_id}'):
            assert browser(people[person]).post(API + path, later).status_code in (404, 405)
    approvals.approve_leave_request(people['manager'], request_id=request_id)
    assert browser(people['employee']).post(f'{API}leave/requests/{request_id}/documents', later).status_code == 404
    assert fetch_all('SELECT id FROM leave_documents') == []


def test_a_request_and_its_documents_are_sent_together_or_not_at_all(people):  # noqa: F811
    good, bad = ('note.png', PNG), ('note.pdf', PNG)
    assert apply(people, good, bad).status_code == 400
    assert apply(people, *[good] * 6).status_code in (400, 422)
    assert apply(people).status_code == 422  # Without files there is the other address.
    assert apply(people, good, leave_type='birthday').status_code == 422
    assert fetch_all('SELECT id FROM leave_requests') == fetch_all('SELECT id FROM leave_documents') == []
    assert fetch_all('SELECT id FROM email_outbox') == []
    sent = apply(people, *[good] * 5, cc_employee_ids=[people['ids']['other'], people['ids']['hr']])
    assert (sent.status_code, len(sent.json()['documents'])) == (201, 5)
    assert fetch_one('SELECT count(*) AS n FROM leave_request_cc')['n'] == 2


@pytest.mark.parametrize('name,content,status', [
    ('a.pdf', pdf(), 201), ('a.JPG', JPG, 201), ('a.jpeg', JPG, 201), ('a.png', PNG, 201),
    ('a.pdf', pdf('secret'), 400), ('a.pdf', PNG, 400), ('a.png', JPG, 400), ('a.jpg', b'<script>', 400),
    ('a.svg', b'<svg/>', 400), ('a.html', b'<p>', 400), ('a', PNG, 400), ('a.png', b'', 400)])
def test_file_types(people, name, content, status):  # noqa: F811
    assert apply(people, (name, content)).status_code == status


def test_a_file_that_is_too_large_is_refused(people):  # noqa: F811
    whole = PNG[:8] + b'x' * (5 * 1024 * 1024 - len(PNG)) + PNG[8:]
    assert apply(people, ('a.png', whole + b'x')).status_code == 400
    # Not even the document that was fine is sent.
    assert apply(people, ('a.png', whole), ('b.png', whole + b'x')).status_code == 400
    assert apply(people, ('a.png', b'x' * (27 * 1024 * 1024))).status_code == 413
    assert fetch_all('SELECT id FROM leave_requests') == []
    assert apply(people, *[('a.png', whole)] * 5).status_code == 201


def test_names_are_made_safe(people):  # noqa: F811
    assert apply(people, ('x' * 200 + '".png', PNG)).json()['documents'][0]['file_name'] == 'x' * 150 + '.png'


def test_documents_are_encrypted_and_opening_them_is_recorded(people, settings):  # noqa: F811
    document, = apply(people, ('diagnosis.png', PNG)).json()['documents']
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

"""Run real workflows as the restricted production roles. Superusers, as used by CI, ignore row-level security."""
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import ProgrammingError, transaction
from ninja.errors import HttpError

from apps.common import permissions as P
from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.db.rls import rls_context
from apps.common.services.actors import current_actor
from apps.common.services.messaging import staff_alert
from apps.hrms.services import (
    approvals, calendar, documents, escalation, holidays, ledger, notifications, requests, special_days, withdrawals,
)
from apps.hrms.services.leave_rules import today_ist
from apps.hrms.tests.test_api import test_hrms_leave_api_end_to_end_workflow as leave_api_workflow
from apps.hrms.tests.test_phase3_db import _make_employee, _make_user, _next_weekday
from apps.people.queries import employees as people_queries
from apps.people.services import organization, roles, team_settings, team_tree
from apps.people.services.employees import patch_employee
from apps.people.services.users import create_person, patch_user

pytestmark = pytest.mark.django_db
SQL = Path(__file__).resolve().parents[3] / 'deployment' / 'sql'


@pytest.fixture
def become():
    # The test transaction is rolled back, which also removes the roles.
    for name in ('roles.sql', 'grants.sql'):
        execute((SQL / name).read_text(encoding='utf-8'), None)
    return lambda role: execute(f'SET LOCAL ROLE {role}')


@pytest.fixture
def people():
    hr = _make_user(email='hr@example.test', name='HR', role='hr', grant_leave_manage=True)
    manager, employee, other = (_make_user(email=f'{name}@example.test', name=name, role='employee')
                                for name in ('manager', 'employee', 'other'))
    ids = {'hr': _make_employee(hr.id), 'manager': _make_employee(manager.id)}
    ids['employee'] = _make_employee(employee.id, manager_id=ids['manager'])
    ids['other'] = _make_employee(other.id, manager_id=ids['hr'])
    for employee_id in ids.values():
        execute("INSERT INTO leave_entries (employee_id,days,kind,note,created_by) VALUES (%s,10,'correction','Opening',%s)",
                (employee_id, hr.id))
    return {'hr': hr, 'manager': manager, 'employee': employee, 'other': other, 'ids': ids}


def denied(statement):
    with pytest.raises(ProgrammingError, match='permission denied|must be owner|row-level security'), transaction.atomic():
        execute(statement)


def submit(person, offset=7, cc=(), uploads=()):
    day = _next_weekday(today_ist() + timedelta(days=offset))
    with rls_context(person.id):
        return requests.submit_leave_request(person, from_day=day, to_day=day, reason='Private', cc_employee_ids=cc, uploads=uploads)


def visible(person, table):
    with rls_context(person.id):
        return fetch_one(f'SELECT COUNT(*) AS n FROM {table}')['n']


@pytest.mark.parametrize('role', ['pravi_app', 'pravi_jobs'])
def test_runtime_roles_cannot_rewrite_history_or_change_the_schema(become, role):
    become(role)
    for statement in ("UPDATE audit_events SET action='x'", 'DELETE FROM audit_events', 'TRUNCATE audit_events',
                      'ALTER TABLE audit_events DISABLE TRIGGER USER', 'UPDATE leave_entries SET days=1',
                      'DELETE FROM users', 'DELETE FROM candidates', 'DELETE FROM django_migrations', 'CREATE TABLE extra (id int)',
                      'ALTER TABLE leave_requests DISABLE ROW LEVEL SECURITY'):
        denied(statement)


def test_scripts_can_be_run_again(become):
    for name in ('roles.sql', 'grants.sql'):
        execute((SQL / name).read_text(encoding='utf-8'), None)
    roles = fetch_all("SELECT rolsuper OR rolcreatedb OR rolcreaterole OR rolbypassrls AS powerful FROM pg_roles WHERE rolname IN ('pravi_migrator','pravi_app','pravi_jobs')")
    assert len(roles) == 3 and not any(row['powerful'] for row in roles)


def test_leave_api_works_as_the_application_role(become, settings):
    become('pravi_app')
    leave_api_workflow(settings)


def test_unfiltered_queries_return_only_permitted_rows(become, people):
    become('pravi_app')
    for table in ('leave_requests', 'leave_entries', 'notifications'):
        assert fetch_one(f'SELECT COUNT(*) AS n FROM {table}')['n'] == 0  # No user context.
    submit(people['employee'])
    assert [visible(people[name], 'leave_requests') for name in ('employee', 'manager', 'hr', 'other')] == [1, 1, 1, 0]
    assert [visible(people[name], 'leave_entries') for name in ('employee', 'manager', 'hr', 'other')] == [1, 2, 4, 1]
    assert [visible(people[name], 'notifications') for name in ('employee', 'manager', 'hr', 'other')] == [0, 1, 0, 0]
    with rls_context(people['other'].id):
        assert execute("UPDATE leave_requests SET status='approved'") == 0
        assert execute('UPDATE notifications SET read_at=now()') == 0
        denied(f"INSERT INTO leave_entries (employee_id,days,kind,created_by) VALUES ('{people['ids']['other']}',50,'correction','{people['other'].id}')")
        denied(f"INSERT INTO leave_requests (employee_id,approver_id,from_day,to_day,days,reason) VALUES "
               f"('{people['ids']['employee']}','{people['ids']['hr']}','2027-03-01','2027-03-01',1,'x')")


def test_cc_recipient_can_open_the_request(become, people):
    become('pravi_app')
    created = submit(people['employee'], cc=[people['ids']['other']])
    assert visible(people['other'], 'leave_requests') == 1
    assert visible(people['other'], 'leave_entries') == 1
    with rls_context(people['other'].id):
        assert requests.get_request_detail(people['other'], request_id=created['id'])['id'] == created['id']


def test_approval_cancellation_and_balances(become, people):
    become('pravi_app')
    created = submit(people['employee'])
    with rls_context(people['manager'].id):
        approvals.approve_leave_request(people['manager'], request_id=created['id'])
        assert notifications.list_my_notifications(people['manager'])
    with rls_context(people['employee'].id):
        assert ledger.get_balance_summary(people['employee'])['available_balance'] == Decimal('9.00')
        with pytest.raises(HttpError):
            requests.cancel_leave_request(people['employee'], request_id=created['id'])
        waiting = withdrawals.ask_to_withdraw(people['employee'], request_id=created['id'], reason='Private')
    assert [visible(people[name], 'leave_withdrawals') for name in ('employee', 'manager', 'hr', 'other')] == [1, 1, 1, 0]
    with rls_context(people['manager'].id):
        withdrawals.approve_withdrawal(people['manager'], withdrawal_id=waiting['withdrawal']['id'])
    with rls_context(people['employee'].id):
        assert ledger.get_balance_summary(people['employee'])['available_balance'] == Decimal('10.00')


def test_nobody_withdraws_their_own_approved_leave_in_the_database(become, people):
    become('pravi_app')
    for name, by in (('employee', 'manager'), ('hr', 'manager')):  # Also not with leave.manage.
        execute('RESET ROLE')
        execute('UPDATE employees SET manager_id=%s WHERE id=%s', (people['ids'][by], people['ids'][name]))
        become('pravi_app')
        created = submit(people[name])
        with rls_context(people[by].id):
            approvals.approve_leave_request(people[by], request_id=created['id'])
        person, employee_id = people[name].id, people['ids'][name]
        with rls_context(person):
            waiting = withdrawals.ask_to_withdraw(people[name], request_id=created['id'], reason='Private')['withdrawal']['id']
            for status in ('cancelled', 'pending', 'rejected'):
                with pytest.raises(ProgrammingError, match='Someone else must decide'), transaction.atomic():
                    execute('UPDATE leave_requests SET status=%s,decided_by=NULL,decided_at=NULL WHERE id=%s', (status, created['id']))
            assert execute("UPDATE leave_withdrawals SET status='approved',decided_by=%s,decided_at=now() WHERE id=%s",
                           (person, waiting)) == 0
            if name == 'employee':
                denied(f"""INSERT INTO leave_entries (employee_id,days,kind,request_id,reversal_of,created_by)
                    VALUES ('{employee_id}',1,'correction','{created['id']}','{created['id']}','{person}')""")


def test_withdrawal_moves_to_a_new_approver_without_leave_access(become, people):
    """A people admin without leave access changes the manager. The new one decides, also if they never saw the leave."""
    admin = _make_user(email='admin@example.test', name='Admin', role='super_admin')
    admin = replace(admin, permissions=frozenset(P.expand({'people.manage'})))
    execute("""INSERT INTO user_permissions (user_id,permission_id,granted_by)
        SELECT %s,id,%s FROM permissions WHERE key=ANY(%s)""", (admin.id, admin.id, list(P.expand({'people.manage'}))))
    become('pravi_app')
    created = submit(people['employee'])
    with rls_context(people['manager'].id):
        approvals.approve_leave_request(people['manager'], request_id=created['id'])
    with rls_context(people['employee'].id):
        waiting = withdrawals.ask_to_withdraw(people['employee'], request_id=created['id'], reason='Private')['withdrawal']['id']
    fetch_one("SELECT set_config('app.current_user_id','',true)")
    patch_employee(admin, people['ids']['employee'], {'manager_id': people['ids']['other']})
    assert visible(admin, 'leave_requests') == visible(admin, 'leave_withdrawals') == 0
    with rls_context(people['other'].id):
        row, = approvals.list_approval_queue(people['other'])
        assert row['withdrawal']['id'] == waiting
        assert approvals.get_approval_detail(people['other'], request_id=created['id'])['applicant_available_balance'] == 9
        assert withdrawals.approve_withdrawal(people['other'], withdrawal_id=waiting)['status'] == 'cancelled'
    with rls_context(people['employee'].id):
        assert ledger.get_balance_summary(people['employee'])['available_balance'] == 10


def test_department_head_decides_a_withdrawal_of_leave_someone_else_approved(become, people):
    """Neither the manager nor a leave manager: only the withdrawal gives this person access."""
    become('pravi_app')
    created = submit(people['employee'])
    with rls_context(people['manager'].id):
        approvals.approve_leave_request(people['manager'], request_id=created['id'])
    execute('RESET ROLE')
    department = fetch_one("INSERT INTO departments (name,head_id) VALUES ('D',%s) RETURNING id", (people['ids']['other'],))['id']
    team = fetch_one("INSERT INTO teams (name,department_id) VALUES ('T',%s) RETURNING id", (department,))['id']
    execute('UPDATE employees SET manager_id=NULL,team_id=%s WHERE id=%s', (team, people['ids']['employee']))
    become('pravi_app')
    assert visible(people['other'], 'leave_requests') == 0
    with rls_context(people['employee'].id):
        waiting = withdrawals.ask_to_withdraw(people['employee'], request_id=created['id'], reason='Private')['withdrawal']['id']
    with rls_context(people['other'].id):
        assert approvals.get_approval_detail(people['other'], request_id=created['id'])['withdrawal']['reason'] == 'Private'
        assert withdrawals.approve_withdrawal(people['other'], withdrawal_id=waiting)['status'] == 'cancelled'


def test_absent_manager_still_escalates_without_exposing_their_leave(become, people):
    become('pravi_app')
    today = today_ist()
    with rls_context(people['manager'].id):
        own = requests.submit_leave_request(people['manager'], from_day=today, to_day=today + timedelta(days=7), reason='Private')
    with rls_context(people['hr'].id):
        approvals.approve_leave_request(people['hr'], request_id=own['id'])
    assert submit(people['employee'], offset=14)['escalated_at'] is not None
    assert visible(people['employee'], 'leave_requests') == 1


def test_people_admin_without_leave_access_moves_only_pending_requests(become, people):
    admin = _make_user(email='admin@example.test', name='Admin', role='super_admin')
    admin = replace(admin, permissions=frozenset(P.expand({'people.manage'})))
    execute("""INSERT INTO user_permissions (user_id,permission_id,granted_by)
        SELECT %s,id,%s FROM permissions WHERE key=ANY(%s)""", (admin.id, admin.id, list(P.expand({'people.manage'}))))
    become('pravi_app')
    created = submit(people['employee'])
    fetch_one("SELECT set_config('app.current_user_id','',true)")  # The people pages set no leave context.
    patch_employee(admin, people['ids']['employee'], {'manager_id': people['ids']['other']})
    assert visible(admin, 'leave_requests') == 0  # The temporary access ended.
    assert visible(people['manager'], 'leave_requests') == 0
    with rls_context(people['other'].id):
        assert approvals.approve_leave_request(people['other'], request_id=created['id'])['status'] == 'approved'


def test_configuration_and_holiday_deletes_still_work(become, people):
    become('pravi_app')
    with rls_context(people['hr'].id):
        holiday = holidays.create_holiday(people['hr'], day=date(today_ist().year + 1, 1, 26), name='Holiday')
        holidays.delete_holiday(people['hr'], holiday_id=holiday['id'])
    for table in ('user_permissions', 'interview_rounds', 'job_feedback_forms', 'google_login_attempts', 'django_session'):
        execute(f'DELETE FROM {table}')


def test_staff_alert_reaches_another_user_once(become, people):
    become('pravi_app')
    recipient = {'user_id': people['other'].id, 'email': people['other'].email}
    for _ in range(2):
        staff_alert(key='same', recipient=recipient, application_id=None, title='Task')
    assert visible(people['other'], 'notifications') == 1


def test_scheduled_jobs_work_as_the_jobs_role(become, people, settings):
    # A weekday this year, on the birthday of someone who has worked here since before it.
    born = _next_weekday(date(today_ist().year, 3, 10))
    execute('UPDATE employees SET joined_on=%s', (date(born.year - 1, 1, 1),))
    record = people_queries.get_record(people['ids']['other'])
    people_queries.update(people['ids']['other'], {**record, 'date_of_birth': born.replace(year=1990)})
    become('pravi_app')
    approved = submit(people['employee'], offset=21)
    with rls_context(people['manager'].id):
        approvals.approve_leave_request(people['manager'], request_id=approved['id'])
    with rls_context(people['employee'].id):
        withdrawals.ask_to_withdraw(people['employee'], request_id=approved['id'], reason='Private')
    submit(people['employee'])
    become('pravi_jobs')
    # No request user: clear the context left behind by the shared test transaction.
    fetch_one("SELECT set_config('app.current_user_id','',true)")
    execute("UPDATE leave_requests SET requested_at=now()-interval '30 days' WHERE status='pending'")
    execute("UPDATE leave_withdrawals SET requested_at=now()-interval '30 days'")
    swept = escalation.run_escalation_sweep(actor_user_id=people['hr'].id)
    assert (len(swept.escalated_request_ids), len(swept.escalated_withdrawal_ids)) == (1, 1)
    assert fetch_one('SELECT COUNT(*) AS n FROM leave_entries')['n'] == 5
    for command in ('prune_recruitment_intake', 'redact_outbox', 'anonymize_candidates', 'verify_audit_chain',
                    'encrypt_existing_pii', 'remind_overdue_reviews', 'remind_missing_feedback', 'remind_retention_review',
                    'prune_assistant'):
        call_command(command)
    settings.SMTP_HOST, settings.EMAIL_FROM = 'smtp.example.test', 'intranet@example.test'
    call_command('send_messages')
    assert mail.outbox and not fetch_all("SELECT id FROM email_outbox WHERE channel='email' AND status<>'sent'")


def test_leave_documents_stay_with_the_people_involved(become, people):
    stranger = _make_user(email='stranger@example.test', name='stranger', role='employee')
    _make_employee(stranger.id)
    become('pravi_app')
    created = submit(people['employee'], cc=[people['ids']['other']],
                     uploads=[SimpleUploadedFile('note.png', b'\x89PNG\r\n\x1a\nIEND')])
    document, = created['documents']
    with rls_context(people['manager'].id):
        assert documents.open_document(people['manager'], document_id=document['id'])['content'].startswith(b'\x89PNG')
    # "other" is copied in, and reads the request and its documents. The stranger has nothing to do with it.
    assert [visible(people[name], 'leave_documents') for name in ('employee', 'manager', 'hr', 'other')] == [1, 1, 1, 1]
    assert visible(stranger, 'leave_documents') == 0
    with rls_context(people['other'].id):
        assert documents.open_document(people['other'], document_id=document['id'])['content'].startswith(b'\x89PNG')
    copy = '''INSERT INTO leave_documents (id,request_id,file_name,mime_type,size_bytes,content_sha256,content_enc,uploaded_by)
        VALUES (gen_random_uuid(),'{}','x','image/png',1,'x','x','{}')'''
    with rls_context(people['manager'].id):
        denied(copy.format(created['id'], people['manager'].id))
    # Nor does the applicant, once the transaction that sent the request is over.
    with rls_context(people['employee'].id):
        execute("UPDATE leave_requests SET requested_at=now()-interval '1 second'")
        denied(copy.format(created['id'], people['employee'].id))
    denied("UPDATE leave_documents SET file_name='x'")
    denied('DELETE FROM leave_documents')


def test_teammates_see_leave_only_through_the_team_rules(become, people):
    owner = _make_user(email='owner@example.test', name='Owner', role='super_admin')
    department = fetch_one("INSERT INTO departments (name) VALUES ('Roles') RETURNING id")['id']
    team = fetch_one("INSERT INTO teams (name,department_id) VALUES ('Roles',%s) RETURNING id", (department,))['id']
    execute('UPDATE employees SET team_id=%s WHERE id=ANY(%s)', (team, [people['ids']['employee'], people['ids']['other']]))
    become('pravi_app')
    created = submit(people['employee'])
    with rls_context(people['manager'].id):
        approvals.approve_leave_request(people['manager'], request_id=created['id'])
    span = {'from_day': today_ist(), 'to_day': today_ist() + timedelta(days=60)}
    assert calendar.get_calendar_feed(people['other'], **span)['leaves'] == []  # The company rule hides everything.
    team_settings.patch_team(owner, team, {'member_leave_view': 'dates'})
    row, = calendar.get_calendar_feed(people['other'], **span)['leaves']
    assert (row['id'], row['leave_type'], row['access']) == (created['id'], None, 'teammate')
    assert visible(people['other'], 'leave_requests') == 0  # The table itself stays closed.
    assert {person['employee_name'] for person in calendar.get_team_today(people['other'])['people']} == {'employee', 'other'}
    team_settings.patch_team(owner, team, {'member_leave_view': 'none'})
    assert calendar.get_calendar_feed(people['other'], **span)['leaves'] == []
    fetch_one("SELECT set_config('app.current_user_id','',true)")
    assert fetch_all('SELECT * FROM app_visible_leave(%s,%s)', (span['from_day'], span['to_day'])) == []


def test_created_roles_and_the_team_tree_as_the_application_role(become, people, settings):
    settings.GOOGLE_ALLOWED_DOMAINS = ('example.test',)
    owner = _make_user(email='owner@example.test', name='Owner', role='super_admin')
    execute("""INSERT INTO user_permissions (user_id,permission_id,granted_by)
        SELECT %s,id,%s FROM permissions WHERE default_roles ? 'super_admin'""", (owner.id, owner.id))
    owner = current_actor(owner)
    become('pravi_app')
    role = roles.create_role(owner, name='Viewer', description='', permissions=['leave.requests'])
    person = create_person(owner, email='v@example.test', name='V', role='employee', permissions={}, custom_role_id=role['id'])
    roles.patch_role(owner, role['id'], {'permissions': ['leave.requests', 'leave.approve']})
    held = """SELECT COUNT(*) AS n FROM user_permissions up JOIN permissions p ON p.id=up.permission_id
        WHERE up.user_id=%s AND NOT p.is_old"""
    assert fetch_one(held, (person['id'],))['n'] == 2
    patch_user(owner, person['id'], {'custom_role_id': None})
    roles.delete_role(owner, role['id'])
    assert roles.patch_built_in_role(owner, 'employee', ['reviews.do'])['permissions'] == sorted(P.expand(['reviews.do']))
    assert fetch_one(held, (person['id'],))['n'] == 1
    roles.patch_built_in_role(owner, 'employee', [])
    assert fetch_one(held, (person['id'],))['n'] == 0
    department = organization.create_department(owner, {'name': 'D', 'head_id': None})['id']
    team = organization.create_team(owner, {'name': 'T', 'department_id': department, 'parent_team_id': None,
                                            'manager_id': people['ids']['manager']})['id']
    assert [p['level'] for p in team_tree.team_tree(owner, team)['people']] == ['manager', 'super_admin']


def test_birthday_leave_is_credited_but_not_requested_as_the_application_role(become, people):
    owner = _make_user(email='owner@example.test', name='Owner', role='super_admin')
    owner = replace(owner, permissions=frozenset(P.expand({'people.manage'})))
    execute("""INSERT INTO user_permissions (user_id,permission_id,granted_by)
        SELECT %s,id,%s FROM permissions WHERE key=ANY(%s)""", (owner.id, owner.id, list(P.expand({'people.manage'}))))
    day = _next_weekday(date(today_ist().year + 1, 6, 9))
    become('pravi_app')
    patch_employee(owner, people['ids']['employee'], {'date_of_birth': day.replace(year=1995)})
    for kind in ('birthday', 'anniversary'):
        with rls_context(people['employee'].id):
            denied(f"INSERT INTO leave_requests (employee_id,leave_type,approver_id,from_day,to_day,days,reason,status,decided_by,decided_at)"
                   f" VALUES ('{people['ids']['employee']}','{kind}','{people['ids']['manager']}','{day}','{day}',1,'x',"
                   f"'approved','{people['employee'].id}',now())")
    with rls_context(people['hr'].id):
        special_days.credit_special_day(people['hr'], employee_id=people['ids']['employee'], year=day.year)
    assert calendar.get_calendar_feed(people['other'], from_day=day, to_day=day)['birthdays'] == []
    feed = calendar.get_calendar_feed(people['manager'], from_day=day, to_day=day)
    assert [row['employee_name'] for row in feed['birthdays']] == ['employee'] and feed['leaves'] == []
    fetch_one("SELECT set_config('app.current_user_id','',true)")
    assert fetch_all('SELECT * FROM app_birthdays(%s,%s)', (day, day)) == []

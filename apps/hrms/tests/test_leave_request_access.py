"""Seeing leave requests, deciding them and changing balances are separate. Runs as the restricted database role."""
from importlib import import_module

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError, ProgrammingError, connection, transaction
from ninja.errors import HttpError

from apps.common import permissions as P
from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.db.management.commands.seed_demo import demo_letter
from apps.common.db.rls import rls_context
from apps.common.services.actors import current_actor
from apps.common.tests.test_database_roles import become, people, submit  # noqa: F401
from apps.hrms.queries import employees as employee_queries
from apps.hrms.services import approvals, calendar, documents, escalation, ledger, requests, special_days, withdrawals
from .test_phase3_db import _make_employee, _make_user

pytestmark = pytest.mark.django_db
GRANT = "INSERT INTO user_permissions (user_id,permission_id,granted_by) SELECT %s,id,%s FROM permissions WHERE key=ANY(%s)"


@pytest.fixture
def person(people):  # noqa: F811
    """Someone with exactly these permissions and nobody reporting to them."""
    def make(*keys):
        user = _make_user(email=f"{'-'.join(keys)}@example.test", name='-'.join(keys), role='employee')
        _make_employee(user.id)
        execute(GRANT, (user.id, user.id, list(P.expand(keys))))
        return current_actor(user)
    return make


@pytest.fixture
def escalated(people):  # noqa: F811
    leave = submit(people['employee'], uploads=[SimpleUploadedFile('note.pdf', demo_letter('Test'))])
    execute('UPDATE leave_requests SET escalated_at=now() WHERE id=%s', (leave['id'],))
    return leave


def refused(status, function, actor, **values):
    """The database also hides a row from whoever may not change it, so 403 can be 404."""
    with rls_context(actor.id), pytest.raises(HttpError) as problem:
        function(actor, **values)
    assert problem.value.status_code in ((403, 404) if status == 403 else (status,))


def test_a_viewer_sees_everything_about_requests_and_decides_nothing(people, person, escalated, become):  # noqa: F811
    viewer = person('leave.requests')
    become('pravi_app')
    with rls_context(viewer.id):
        assert [row['id'] for row in requests.list_requests(viewer, scope='all')] == [escalated['id']]
        detail = requests.get_request_detail(viewer, request_id=escalated['id'])
        assert detail['reason'] == 'Private'
        assert documents.open_document(viewer, document_id=detail['documents'][0]['id'])['content']
        month = calendar.get_calendar_feed(viewer, from_day=escalated['from_day'], to_day=escalated['to_day'])
        assert [row['employee_name'] for row in month['leaves']] == ['employee']
        assert not approvals.list_approval_queue(viewer, status='pending')
        assert fetch_all('SELECT id FROM leave_entries') == []
        assert execute("UPDATE leave_requests SET status='approved'") in (0, None)
        assert fetch_one('SELECT status FROM leave_requests')['status'] == 'pending'
    refused(403, approvals.approve_leave_request, viewer, request_id=escalated['id'])
    refused(403, approvals.reject_leave_request, viewer, request_id=escalated['id'], decision_note='No')
    refused(403, approvals.get_approval_detail, viewer, request_id=escalated['id'])
    refused(403, requests.cancel_leave_request, viewer, request_id=escalated['id'])
    refused(403, lambda actor: escalation.run_escalation_sweep(actor=actor), viewer)


def test_an_approver_decides_escalated_leave_and_withdrawals_but_not_balances(people, person, escalated, become):  # noqa: F811
    approver = person('leave.requests', 'leave.approve')
    become('pravi_app')
    with rls_context(approver.id):
        assert [row['id'] for row in approvals.list_approval_queue(approver, status='pending')] == [escalated['id']]
        approvals.approve_leave_request(approver, request_id=escalated['id'])
    with rls_context(people['employee'].id):
        asked = withdrawals.ask_to_withdraw(people['employee'], request_id=escalated['id'], reason='Not needed')
    execute('RESET ROLE')
    execute('UPDATE leave_withdrawals SET escalated_at=now()')
    become('pravi_app')
    with rls_context(approver.id):
        withdrawals.approve_withdrawal(approver, withdrawal_id=asked['withdrawal']['id'])
        assert fetch_one('SELECT status FROM leave_requests')['status'] == 'cancelled'
        assert fetch_one('SELECT SUM(days) AS n FROM leave_entries WHERE request_id=%s', (escalated['id'],))['n'] == 0
    refused(403, ledger.create_correction, approver, employee_id=people['ids']['employee'], days=1, note='x')
    with rls_context(approver.id), pytest.raises(ProgrammingError, match='row-level security'), transaction.atomic():
        execute("INSERT INTO leave_entries (employee_id,days,kind,note,created_by) VALUES (%s,5,'correction','x',%s)",
                (people['ids']['employee'], approver.id))


def test_whoever_changes_balances_does_not_see_or_decide_requests(people, person, escalated, become):  # noqa: F811
    keeper = person('leave.manage')
    born = escalated['from_day'].replace(year=1992)
    execute('UPDATE employees SET date_of_birth=%s WHERE id IN (%s,%s)', (born, people['ids']['employee'], people['ids']['other']))
    become('pravi_app')
    with rls_context(keeper.id):
        assert fetch_all('SELECT id FROM leave_requests') == []
        ledger.create_correction(keeper, employee_id=people['ids']['employee'], days=1, note='Extra day')
    refused(403, requests.list_requests, keeper, scope='all')
    refused(403, approvals.approve_leave_request, keeper, request_id=escalated['id'])
    # The birthday falls on leave they cannot see. It is still refused, and works for someone without leave.
    year = escalated['from_day'].year
    refused(409, special_days.credit_special_day, keeper, employee_id=people['ids']['employee'], year=year)
    with rls_context(keeper.id):
        credited = special_days.credit_special_day(keeper, employee_id=people['ids']['other'], year=year)
        requests.cancel_leave_request(keeper, request_id=credited['id'])


def test_escalated_leave_goes_to_people_who_approve(people, person):  # noqa: F811
    execute('DELETE FROM user_permissions')
    person('leave.manage'), person('leave.requests')
    approver = person('leave.requests', 'leave.approve')
    fallback = employee_queries.find_fallback_leave_manager(people['ids']['employee'])
    assert fallback['user_id'] == approver.id


def test_the_migration_keeps_what_people_could_do(people, person):  # noqa: F811
    manager = person('leave.manage')
    execute("""DELETE FROM user_permissions WHERE permission_id IN
        (SELECT id FROM permissions WHERE key IN ('leave.requests','leave.approve'))""")
    migration = import_module('apps.common.db.migrations.0024_leave_request_access').Migration.operations[0]
    execute("""DELETE FROM user_permissions WHERE user_id=%s""", (people['hr'].id,))
    with connection.cursor() as cursor:
        with pytest.raises(DatabaseError, match='only part'), transaction.atomic():
            cursor.execute(migration.reverse_sql)
    execute(GRANT, (manager.id, manager.id, ['leave.requests', 'leave.approve']))
    with connection.cursor() as cursor:
        cursor.execute(migration.reverse_sql)
        cursor.execute(migration.sql)
    held = {row['key'] for row in fetch_all("""SELECT p.key FROM user_permissions up JOIN permissions p
        ON p.id=up.permission_id WHERE up.user_id=%s""", (manager.id,))}
    assert {'leave.manage', 'leave.requests', 'leave.approve'} <= held

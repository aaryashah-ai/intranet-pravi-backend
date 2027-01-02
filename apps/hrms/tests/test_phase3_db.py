"""PostgreSQL integration tests for Phase 3: escalation, calendar access, and notifications/outbox."""

from datetime import date, datetime, timedelta
from decimal import Decimal
import json
from uuid import UUID, uuid4

import pytest

django = pytest.importorskip("django")

from apps.common import permissions as P
from apps.common.authentication import AuthenticatedUser  # noqa: E402
from apps.common.db.queries import execute, fetch_all, fetch_one  # noqa: E402
from apps.hrms.services import approvals as approval_service  # noqa: E402
from apps.hrms.services import calendar as calendar_service  # noqa: E402
from apps.hrms.services import escalation as escalation_service  # noqa: E402
from apps.hrms.services import ledger as ledger_service  # noqa: E402
from apps.hrms.services import notifications as notification_service  # noqa: E402
from apps.hrms.services import requests as request_service  # noqa: E402
from apps.hrms.services.leave_rules import IST, UTC, today_ist  # noqa: E402


def _make_user(*, email: str, name: str, role: str, grant_leave_manage: bool = False) -> AuthenticatedUser:
    row = fetch_one(
        """
        INSERT INTO users (email, name, role, is_active)
        VALUES (%s, %s, %s, TRUE)
        RETURNING id, email, name, role
        """,
        (email, name, role),
    )
    user_id = row["id"]
    perms: set[str] = set()
    if grant_leave_manage:
        perms |= P.expand({"leave.manage", "leave.requests", "leave.approve", "holidays.manage"})
        execute(
            """
            INSERT INTO user_permissions (user_id, permission_id, granted_by)
            SELECT %s, id, %s FROM permissions WHERE key = ANY(%s)
            """,
            (user_id, user_id, list(perms)),
        )
    return AuthenticatedUser(
        id=user_id,
        email=row["email"],
        name=row["name"],
        role=row["role"],
        permissions=frozenset(perms),
    )


def _make_employee(user_id: UUID, *, manager_id: UUID | None = None, team_id: UUID | None = None) -> UUID:
    row = fetch_one(
        """
        INSERT INTO employees (
            user_id, job_title, manager_id, team_id, joined_on,
            phone, personal_email, address
        )
        VALUES (%s, 'Engineer', %s, %s, %s, '+91-8888888888', 'secret@home.test', 'Home Address')
        RETURNING id
        """,
        (user_id, manager_id, team_id, date(2025, 1, 1)),
    )
    return row["id"]


def _next_weekday(start: date) -> date:
    day = start
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return day


@pytest.mark.django_db
def test_notifications_cc_privacy_and_outbox_dedupe():
    hr = _make_user(email=f"hr-{uuid4()}@pravi.test", name="HR", role="hr", grant_leave_manage=True)
    mgr_user = _make_user(email=f"mgr-{uuid4()}@pravi.test", name="Manager", role="employee")
    emp_user = _make_user(email=f"emp-{uuid4()}@pravi.test", name="Rohan", role="employee")
    cc_user = _make_user(email=f"cc-{uuid4()}@pravi.test", name="CC Teammate", role="employee")

    _make_employee(hr.id)
    mgr_emp = _make_employee(mgr_user.id)
    emp_id = _make_employee(emp_user.id, manager_id=mgr_emp)
    cc_emp = _make_employee(cc_user.id, manager_id=mgr_emp)

    ledger_service.create_correction(hr, employee_id=emp_id, days=Decimal("10.00"), note="Seed")
    execute("DELETE FROM notifications")  # The message about these days.

    start = _next_weekday(today_ist() + timedelta(days=7))
    req = request_service.submit_leave_request(
        emp_user,
        from_day=start,
        to_day=start,
        reason="Confidential medical checkup",
        cc_employee_ids=[cc_emp],
    )

    # Manager and CC notified; HR NOT notified on normal submission
    assert len(notification_service.list_my_notifications(mgr_user)) == 1
    assert len(notification_service.list_my_notifications(cc_user)) == 1
    assert len(notification_service.list_my_notifications(hr)) == 0

    # Retrying notification helper does not duplicate outbox rows
    before_count = fetch_one("SELECT COUNT(*) AS c FROM email_outbox")["c"]
    notification_service.notify_leave_submitted(actor_user_id=emp_user.id, request_id=req["id"])
    after_count = fetch_one("SELECT COUNT(*) AS c FROM email_outbox")["c"]
    assert before_count == after_count

    # Private reason never appears in outbox or portal notifications
    outbox_rows = fetch_all("SELECT subject, body, data FROM email_outbox")
    assert "Confidential medical checkup" not in json.dumps(outbox_rows)

    # Manager approves -> applicant and CC notified; HR still not copied
    approval_service.approve_leave_request(mgr_user, request_id=req["id"], decision_note="Private mgr note")
    assert len(notification_service.list_my_notifications(emp_user)) == 1
    assert len(notification_service.list_my_notifications(cc_user)) == 2
    assert len(notification_service.list_my_notifications(hr)) == 0
    assert "Private mgr note" not in json.dumps(fetch_all("SELECT subject, body, data FROM email_outbox"))


@pytest.mark.django_db
def test_escalation_sweep_respects_working_days_and_idempotency():
    hr = _make_user(email=f"hr-{uuid4()}@pravi.test", name="HR", role="hr", grant_leave_manage=True)
    mgr_user = _make_user(email=f"mgr-{uuid4()}@pravi.test", name="Mgr", role="employee")
    emp_user = _make_user(email=f"emp-{uuid4()}@pravi.test", name="Emp", role="employee")

    _make_employee(hr.id)
    mgr_emp = _make_employee(mgr_user.id)
    emp_id = _make_employee(emp_user.id, manager_id=mgr_emp)

    # Submitted Friday 2026-12-18 10:00 IST; Monday 2026-12-21 is a holiday
    execute("INSERT INTO holidays (day, name) VALUES (%s, 'Special Holiday')", (date(2026, 12, 21),))
    submitted_utc = datetime(2026, 12, 18, 10, 0, tzinfo=IST).astimezone(UTC)
    req = fetch_one(
        """
        INSERT INTO leave_requests (employee_id, from_day, to_day, days, reason, status, approver_id, requested_at)
        VALUES (%s, %s, %s, 1.00, 'Need leave', 'pending', %s, %s)
        RETURNING id
        """,
        (emp_id, date(2026, 12, 28), date(2026, 12, 28), mgr_emp, submitted_utc),
    )

    # Tuesday 2026-12-22: only 1 working day elapsed -> NOT escalated
    tue_utc = datetime(2026, 12, 22, 12, 0, tzinfo=IST).astimezone(UTC)
    res_tue = escalation_service.run_escalation_sweep(actor=hr, now=tue_utc)
    assert res_tue.escalated_count == 0

    # Wednesday 2026-12-23: 2 working days elapsed -> escalated
    wed_utc = datetime(2026, 12, 23, 12, 0, tzinfo=IST).astimezone(UTC)
    res_wed = escalation_service.run_escalation_sweep(actor=hr, now=wed_utc)
    assert res_wed.escalated_count == 1
    assert res_wed.escalated_request_ids == (req["id"],)

    # Re-running is idempotent
    res_rerun = escalation_service.run_escalation_sweep(actor=hr, now=wed_utc)
    assert res_rerun.escalated_count == 0


@pytest.mark.django_db
def test_calendar_scoping_and_no_pii_leak():
    hr = _make_user(email=f"hr-{uuid4()}@pravi.test", name="HR", role="hr", grant_leave_manage=True)
    mgr_user = _make_user(email=f"mgr-{uuid4()}@pravi.test", name="Mgr", role="employee")
    emp_user = _make_user(email=f"emp-{uuid4()}@pravi.test", name="Emp", role="employee")
    peer_user = _make_user(email=f"peer-{uuid4()}@pravi.test", name="Peer", role="employee")

    mgr_emp = _make_employee(mgr_user.id)
    emp_id = _make_employee(emp_user.id, manager_id=mgr_emp)
    _make_employee(peer_user.id, manager_id=mgr_emp)

    ledger_service.create_correction(hr, employee_id=emp_id, days=Decimal("5.00"), note="Seed")
    day = _next_weekday(today_ist() + timedelta(days=5))
    request_service.submit_leave_request(emp_user, from_day=day, to_day=day, reason="Secret reason")

    mgr_cal = calendar_service.get_calendar_feed(mgr_user, from_day=day, to_day=day)
    assert len(mgr_cal["leaves"]) == 1
    leave_item = mgr_cal["leaves"][0]
    assert "reason" not in leave_item
    assert "phone" not in leave_item
    assert "personal_email" not in leave_item

    # Peer without direct reports only sees their own leaves (0)
    peer_cal = calendar_service.get_calendar_feed(peer_user, from_day=day, to_day=day)
    assert peer_cal["leaves"] == []

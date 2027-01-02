"""PostgreSQL integration and concurrency tests for Phase 2: requests, approvals, cancellation."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal
import json
from uuid import UUID, uuid4

import pytest

django = pytest.importorskip("django")
from django.db import connections  # noqa: E402
from ninja.errors import HttpError  # noqa: E402

from apps.common import permissions as P
from apps.common.authentication import AuthenticatedUser  # noqa: E402
from apps.common.db.queries import execute, fetch_all, fetch_one  # noqa: E402
from apps.hrms.services import approvals as approval_service  # noqa: E402
from apps.hrms.services import holidays as holiday_service  # noqa: E402
from apps.hrms.services import ledger as ledger_service  # noqa: E402
from apps.hrms.services import requests as request_service  # noqa: E402
from apps.hrms.services.leave_rules import today_ist  # noqa: E402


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


def _make_employee(user_id: UUID, *, manager_id: UUID | None = None) -> UUID:
    row = fetch_one(
        """
        INSERT INTO employees (
            user_id, job_title, manager_id, joined_on,
            phone, personal_email, address
        )
        VALUES (%s, 'Engineer', %s, %s, '+91-9999999999', 'private@personal.test', 'Private Address')
        RETURNING id
        """,
        (user_id, manager_id, date(2025, 1, 1)),
    )
    return row["id"]


def _next_weekday(start: date) -> date:
    day = start
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return day


@pytest.mark.django_db
def test_submit_approve_and_cancel_approved_leave_with_audit_privacy():
    hr = _make_user(email=f"hr-{uuid4()}@pravi.test", name="HR Admin", role="hr", grant_leave_manage=True)
    mgr_user = _make_user(email=f"mgr-{uuid4()}@pravi.test", name="Manager", role="employee")
    emp_user = _make_user(email=f"emp-{uuid4()}@pravi.test", name="Priya", role="employee")
    cc_user = _make_user(email=f"cc-{uuid4()}@pravi.test", name="Teammate", role="employee")
    other_user = _make_user(email=f"other-{uuid4()}@pravi.test", name="Stranger", role="employee")

    mgr_emp = _make_employee(mgr_user.id)
    emp_id = _make_employee(emp_user.id, manager_id=mgr_emp)
    cc_emp = _make_employee(cc_user.id, manager_id=mgr_emp)
    _make_employee(other_user.id, manager_id=mgr_emp)

    ledger_service.create_correction(hr, employee_id=emp_id, days=Decimal("10.00"), note="Initial balance")

    start = _next_weekday(today_ist() + timedelta(days=14))
    holiday_day = _next_weekday(start + timedelta(days=1))
    end = _next_weekday(holiday_day + timedelta(days=1))
    holiday_service.create_holiday(hr, day=holiday_day, name="Company Holiday")

    created = request_service.submit_leave_request(
        emp_user,
        from_day=start,
        to_day=end,
        reason="Private family wedding",
        cc_employee_ids=[cc_emp],
    )
    assert created["status"] == "pending"
    assert created["days"] == Decimal("2.00")  # start + end; holiday_day and weekends excluded
    assert created["approver_id"] == mgr_emp

    # Overlap rejected
    with pytest.raises(HttpError) as overlap_exc:
        request_service.submit_leave_request(
            emp_user, from_day=start, to_day=end, reason="Duplicate"
        )
    assert overlap_exc.value.status_code == 409

    # Unrelated employee cannot read request detail; CC recipient can; no PII exposed
    with pytest.raises(HttpError) as forbidden_detail:
        request_service.get_request_detail(other_user, request_id=created["id"])
    assert forbidden_detail.value.status_code == 403

    cc_detail = request_service.get_request_detail(cc_user, request_id=created["id"])
    assert "phone" not in cc_detail
    assert "personal_email" not in cc_detail
    assert "address" not in cc_detail

    # Self-approval forbidden even if employee somehow had leave.manage
    with pytest.raises(HttpError) as self_app:
        approval_service.approve_leave_request(emp_user, request_id=created["id"])
    assert self_app.value.status_code == 403

    # Manager approves -> balance drops from 10.00 to 8.00
    approved = approval_service.approve_leave_request(mgr_user, request_id=created["id"], decision_note="Approved")
    assert approved["status"] == "approved"
    assert ledger_service.get_balance_summary(emp_user)["available_balance"] == Decimal("8.00")

    # Repeated approval fails with 409 and does not double-debit
    with pytest.raises(HttpError) as repeat_exc:
        approval_service.approve_leave_request(mgr_user, request_id=created["id"])
    assert repeat_exc.value.status_code == 409
    assert ledger_service.get_balance_summary(emp_user)["available_balance"] == Decimal("8.00")

    # The employee cannot cancel approved leave alone. HR takes it back -> balance restored to 10.00
    with pytest.raises(HttpError) as alone:
        request_service.cancel_leave_request(emp_user, request_id=created["id"])
    assert alone.value.status_code == 403
    cancelled = request_service.cancel_leave_request(hr, request_id=created["id"], note="Plans changed")
    assert cancelled["status"] == "cancelled"
    assert ledger_service.get_balance_summary(emp_user)["available_balance"] == Decimal("10.00")

    # Repeated cancellation returns 409 and does not double-credit
    with pytest.raises(HttpError) as repeat_cancel:
        request_service.cancel_leave_request(emp_user, request_id=created["id"])
    assert repeat_cancel.value.status_code == 409
    assert ledger_service.get_balance_summary(emp_user)["available_balance"] == Decimal("10.00")

    # Audit events must not contain private leave reason or employee name
    audits = fetch_all(
        "SELECT new_value FROM audit_events WHERE entity = 'leave_requests' AND entity_id = %s",
        (str(created["id"]),),
    )
    serialized = json.dumps([a["new_value"] for a in audits])
    assert "Private family wedding" not in serialized
    assert "Priya" not in serialized


@pytest.mark.django_db
def test_manager_away_triggers_immediate_hr_escalation_and_reject_requires_reason():
    hr = _make_user(email=f"hr-{uuid4()}@pravi.test", name="HR", role="hr", grant_leave_manage=True)
    mgr_user = _make_user(email=f"mgr-{uuid4()}@pravi.test", name="Manager", role="employee")
    emp_user = _make_user(email=f"emp-{uuid4()}@pravi.test", name="Employee", role="employee")

    _make_employee(hr.id)
    mgr_emp = _make_employee(mgr_user.id)
    emp_id = _make_employee(emp_user.id, manager_id=mgr_emp)

    # Put manager on approved leave today so manager is "away"
    today = today_ist()
    execute(
        """
        INSERT INTO leave_requests (employee_id, from_day, to_day, days, reason, status, approver_id, decided_by, decided_at)
        VALUES (%s, %s, %s, 1.00, 'Away', 'approved', %s, %s, now())
        """,
        (mgr_emp, today, today, emp_id, hr.id),
    )
    ledger_service.create_correction(hr, employee_id=emp_id, days=Decimal("5.00"), note="Credit")

    start = _next_weekday(today + timedelta(days=5))
    req = request_service.submit_leave_request(emp_user, from_day=start, to_day=start, reason="Trip")
    assert req["escalated_at"] is not None

    with pytest.raises(HttpError) as empty_reason:
        approval_service.reject_leave_request(hr, request_id=req["id"], decision_note="   ")
    assert empty_reason.value.status_code == 400

    rejected = approval_service.reject_leave_request(hr, request_id=req["id"], decision_note="Coverage needed")
    assert rejected["status"] == "rejected"
    assert ledger_service.get_balance_summary(emp_user)["available_balance"] == Decimal("5.00")


@pytest.mark.django_db(transaction=True)
def test_concurrent_approvals_cannot_overspend_balance():
    """What the balance does not cover is unpaid, whichever is approved first."""
    hr = _make_user(email=f"hr-{uuid4()}@pravi.test", name="HR", role="hr", grant_leave_manage=True)
    mgr_user = _make_user(email=f"mgr-{uuid4()}@pravi.test", name="Mgr", role="employee")
    emp_user = _make_user(email=f"emp-{uuid4()}@pravi.test", name="Emp", role="employee")

    mgr_emp = _make_employee(mgr_user.id)
    emp_id = _make_employee(emp_user.id, manager_id=mgr_emp)
    ledger_service.create_correction(hr, employee_id=emp_id, days=Decimal("5.00"), note="Initial 5 days")

    # Insert two pending 3-day requests (total 6 > 5) so concurrent approvals race on the 5-day balance
    d1 = _next_weekday(today_ist() + timedelta(days=10))
    d2 = _next_weekday(today_ist() + timedelta(days=20))
    r1 = fetch_one(
        """
        INSERT INTO leave_requests (employee_id, from_day, to_day, days, reason, status, approver_id)
        VALUES (%s, %s, %s, 3.00, 'Req 1', 'pending', %s) RETURNING id
        """,
        (emp_id, d1, d1, mgr_emp),
    )
    r2 = fetch_one(
        """
        INSERT INTO leave_requests (employee_id, from_day, to_day, days, reason, status, approver_id)
        VALUES (%s, %s, %s, 3.00, 'Req 2', 'pending', %s) RETURNING id
        """,
        (emp_id, d2, d2, mgr_emp),
    )

    def _approve(req_id: UUID) -> str:
        connections.close_all()
        try:
            approval_service.approve_leave_request(mgr_user, request_id=req_id)
            return "ok"
        except HttpError as exc:
            return f"err:{exc.status_code}"
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = sorted(pool.map(_approve, [r1["id"], r2["id"]]))

    assert results == ["ok", "ok"]
    summary = ledger_service.get_balance_summary(emp_user)
    assert (summary["available_balance"], summary["total_taken"], summary["unpaid_days"]) == (0, 5, 1)

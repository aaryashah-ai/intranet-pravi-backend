"""End-to-end HTTP API tests for /api/v1/hrms/ routes."""

from datetime import date, timedelta
from decimal import Decimal
import json
from uuid import UUID, uuid4

import pytest

django = pytest.importorskip("django")
from django.test import Client  # noqa: E402

from apps.common.db.queries import execute, fetch_one  # noqa: E402
from apps.hrms.services.leave_rules import today_ist  # noqa: E402


def _seed_user(*, email: str, name: str, role: str, grant_leave_manage: bool = False) -> UUID:
    row = fetch_one(
        """
        INSERT INTO users (email, name, role, is_active)
        VALUES (%s, %s, %s, TRUE)
        RETURNING id
        """,
        (email, name, role),
    )
    user_id = row["id"]
    if grant_leave_manage:
        perm = fetch_one("SELECT id FROM permissions WHERE key = 'leave.manage'")
        execute(
            "INSERT INTO user_permissions (user_id, permission_id, granted_by) VALUES (%s, %s, %s)",
            (user_id, perm["id"], user_id),
        )
    return user_id


def _seed_employee(user_id: UUID, *, manager_id: UUID | None = None) -> UUID:
    row = fetch_one(
        """
        INSERT INTO employees (user_id, job_title, manager_id, joined_on)
        VALUES (%s, 'Engineer', %s, %s)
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


def _headers(user_id: UUID) -> dict[str, str]:
    return {"HTTP_X_DEV_USER_ID": str(user_id)}


@pytest.mark.django_db
def test_hrms_leave_api_end_to_end_workflow():
    client = Client()
    hr_user = _seed_user(email=f"hr-{uuid4()}@pravi.test", name="HR", role="hr", grant_leave_manage=True)
    mgr_user = _seed_user(email=f"mgr-{uuid4()}@pravi.test", name="Manager", role="employee")
    emp_user = _seed_user(email=f"emp-{uuid4()}@pravi.test", name="Employee", role="employee")

    _seed_employee(hr_user)
    mgr_emp = _seed_employee(mgr_user)
    emp_id = _seed_employee(emp_user, manager_id=mgr_emp)

    # Unauthenticated request returns 401
    unauth = client.get("/api/v1/hrms/leave/dashboard")
    assert unauth.status_code == 401

    # Employee cannot create a holiday or ledger correction (403)
    h_day = _next_weekday(today_ist() + timedelta(days=12))
    forbidden_holiday = client.post(
        "/api/v1/hrms/holidays",
        data=json.dumps({"day": h_day.isoformat(), "name": "Blocked"}),
        content_type="application/json",
        **_headers(emp_user),
    )
    assert forbidden_holiday.status_code == 403

    # HR creates holiday (201) and runs quarterly credit (200)
    created_holiday = client.post(
        "/api/v1/hrms/holidays",
        data=json.dumps({"day": h_day.isoformat(), "name": "Test Holiday"}),
        content_type="application/json",
        **_headers(hr_user),
    )
    assert created_holiday.status_code == 201

    credit_res = client.post(
        "/api/v1/hrms/leave/jobs/quarterly-credits",
        data=json.dumps({"period": "2026-Q4"}),
        content_type="application/json",
        **_headers(hr_user),
    )
    assert credit_res.status_code == 200
    assert credit_res.json()["created_entries"] == 3

    # Employee previews working days around the holiday
    leave_day = _next_weekday(h_day + timedelta(days=1))
    preview = client.post(
        "/api/v1/hrms/leave/calculate-days",
        data=json.dumps({"from_day": h_day.isoformat(), "to_day": leave_day.isoformat()}),
        content_type="application/json",
        **_headers(emp_user),
    )
    assert preview.status_code == 200
    assert Decimal(str(preview.json()["working_days"])) == Decimal("1.00")

    # Employee applies for leave (201)
    apply_res = client.post(
        "/api/v1/hrms/leave/requests",
        data=json.dumps(
            {
                "from_day": h_day.isoformat(),
                "to_day": leave_day.isoformat(),
                "reason": "Personal time off",
            }
        ),
        content_type="application/json",
        **_headers(emp_user),
    )
    assert apply_res.status_code == 201
    req_id = apply_res.json()["id"]

    # Self-approval denied (403)
    self_app = client.post(
        f"/api/v1/hrms/leave/approvals/{req_id}/approve",
        data=json.dumps({}),
        content_type="application/json",
        **_headers(emp_user),
    )
    assert self_app.status_code == 403

    # Manager sees queue and approves (200)
    queue = client.get("/api/v1/hrms/leave/approvals", **_headers(mgr_user))
    assert queue.status_code == 200
    assert len(queue.json()) == 1

    approve_res = client.post(
        f"/api/v1/hrms/leave/approvals/{req_id}/approve",
        data=json.dumps({"decision_note": "Approved"}),
        content_type="application/json",
        **_headers(mgr_user),
    )
    assert approve_res.status_code == 200
    assert approve_res.json()["status"] == "approved"

    # Employee dashboard & balance reflect 7.00 - 1.00 = 6.00
    dash = client.get("/api/v1/hrms/leave/dashboard", **_headers(emp_user))
    assert dash.status_code == 200
    assert Decimal(str(dash.json()["balance"]["available_balance"])) == Decimal("6.00")

    # Ledger shows quarter_credit + leave_taken
    ledger = client.get("/api/v1/hrms/leave/ledger", **_headers(emp_user))
    assert ledger.status_code == 200
    assert {row["kind"] for row in ledger.json()} == {"leave_taken", "quarter_credit"}

    # Employee receives notification and marks it read
    notifs = client.get("/api/v1/hrms/notifications", **_headers(emp_user))
    assert notifs.status_code == 200
    assert len(notifs.json()) == 1
    notif_id = notifs.json()[0]["id"]
    mark_read = client.post(f"/api/v1/hrms/notifications/{notif_id}/read", **_headers(emp_user))
    assert mark_read.status_code == 200
    assert mark_read.json()["read_at"] is not None

    # Employee cancels future approved leave -> balance restored to 7.00
    cancel_res = client.post(
        f"/api/v1/hrms/leave/requests/{req_id}/cancel",
        data=json.dumps({"note": "Cancelled"}),
        content_type="application/json",
        **_headers(emp_user),
    )
    assert cancel_res.status_code == 200
    assert cancel_res.json()["status"] == "cancelled"

    bal_after = client.get("/api/v1/hrms/leave/balance", **_headers(emp_user))
    assert bal_after.status_code == 200
    assert Decimal(str(bal_after.json()["available_balance"])) == Decimal("7.00")
    assert bal_after.json()["employee_id"] == str(emp_id)

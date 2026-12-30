"""End-to-end HTTP API tests for /api/v1/hrms/ routes."""

from datetime import date, timedelta
from decimal import Decimal
import json
from uuid import UUID

import pytest

django = pytest.importorskip("django")
from django.test import Client  # noqa: E402

from apps.common.db.queries import fetch_one  # noqa: E402
from apps.common.tests.test_authentication import create_user, login_session  # noqa: E402
from apps.hrms.services.leave_rules import period_for_date, today_ist  # noqa: E402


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


@pytest.mark.django_db
def test_hrms_leave_api_end_to_end_workflow(settings):
    settings.GOOGLE_ALLOWED_DOMAINS = ("example.test",)
    client = Client()
    hr_user = create_user(role="hr", permissions=("leave.manage", "leave.requests", "leave.approve", "holidays.manage"))
    mgr_user = create_user()
    emp_user = create_user()

    hr_client, mgr_client, emp_client = Client(), Client(), Client()
    login_session(hr_client, hr_user)
    login_session(mgr_client, mgr_user)
    login_session(emp_client, emp_user)

    _seed_employee(hr_user)
    mgr_emp = _seed_employee(mgr_user)
    emp_id = _seed_employee(emp_user, manager_id=mgr_emp)

    # Unauthenticated request returns 401
    unauth = client.get("/api/v1/hrms/leave/dashboard")
    assert unauth.status_code == 401

    # Employee cannot create a holiday or ledger correction (403)
    h_day = _next_weekday(today_ist() + timedelta(days=12))
    forbidden_holiday = emp_client.post(
        "/api/v1/hrms/holidays",
        data=json.dumps({"day": h_day.isoformat(), "name": "Blocked"}),
        content_type="application/json",
    )
    assert forbidden_holiday.status_code == 403

    # HR creates holiday (201) and runs quarterly credit (200)
    created_holiday = hr_client.post(
        "/api/v1/hrms/holidays",
        data=json.dumps({"day": h_day.isoformat(), "name": "Test Holiday"}),
        content_type="application/json",
    )
    assert created_holiday.status_code == 201

    credit_res = hr_client.post(
        "/api/v1/hrms/leave/jobs/credits",
        data=json.dumps({"period": period_for_date("quarter", today_ist())}),
        content_type="application/json",
    )
    assert credit_res.status_code == 200
    assert credit_res.json()["created_entries"] == 3

    # Employee previews working days around the holiday
    leave_day = _next_weekday(h_day + timedelta(days=1))
    preview = emp_client.post(
        "/api/v1/hrms/leave/calculate-days",
        data=json.dumps({"from_day": h_day.isoformat(), "to_day": leave_day.isoformat()}),
        content_type="application/json",
    )
    assert preview.status_code == 200
    assert Decimal(str(preview.json()["working_days"])) == Decimal("1.00")

    # Employee applies for leave (201)
    apply_res = emp_client.post(
        "/api/v1/hrms/leave/requests",
        data=json.dumps(
            {
                "from_day": h_day.isoformat(),
                "to_day": leave_day.isoformat(),
                "reason": "Personal time off",
            }
        ),
        content_type="application/json",
    )
    assert apply_res.status_code == 201
    req_id = apply_res.json()["id"]

    # Self-approval denied (403)
    self_app = emp_client.post(
        f"/api/v1/hrms/leave/approvals/{req_id}/approve",
        data=json.dumps({}),
        content_type="application/json",
    )
    assert self_app.status_code == 403

    # Manager sees queue and approves (200)
    queue = mgr_client.get("/api/v1/hrms/leave/approvals")
    assert queue.status_code == 200
    assert len(queue.json()) == 1

    approve_res = mgr_client.post(
        f"/api/v1/hrms/leave/approvals/{req_id}/approve",
        data=json.dumps({"decision_note": "Approved"}),
        content_type="application/json",
    )
    assert approve_res.status_code == 200
    assert approve_res.json()["status"] == "approved"

    # Employee dashboard & balance reflect 7.00 - 1.00 = 6.00
    dash = emp_client.get("/api/v1/hrms/leave/dashboard")
    assert dash.status_code == 200
    assert Decimal(str(dash.json()["balance"]["available_balance"])) == Decimal("6.00")

    # Ledger shows quarter_credit + leave_taken
    ledger = emp_client.get("/api/v1/hrms/leave/ledger")
    assert ledger.status_code == 200
    assert {row["kind"] for row in ledger.json()} == {"leave_taken", "quarter_credit"}

    # Employee receives notification and marks it read
    notifs = emp_client.get("/api/v1/hrms/notifications")
    assert notifs.status_code == 200
    assert len(notifs.json()) == 1
    notif_id = notifs.json()[0]["id"]
    mark_read = emp_client.post(f"/api/v1/hrms/notifications/{notif_id}/read")
    assert mark_read.status_code == 200
    assert mark_read.json()["read_at"] is not None

    # Approved leave needs the manager's agreement to be withdrawn -> balance restored to 7.00
    alone = emp_client.post(f"/api/v1/hrms/leave/requests/{req_id}/cancel", data="{}", content_type="application/json")
    assert alone.status_code == 403
    asked = emp_client.post(
        f"/api/v1/hrms/leave/requests/{req_id}/withdrawals",
        data=json.dumps({"reason": "Plans changed"}),
        content_type="application/json",
    )
    assert asked.status_code == 201 and asked.json()["status"] == "approved"
    withdrawn = mgr_client.post(
        f"/api/v1/hrms/leave/withdrawals/{asked.json()['withdrawal']['id']}/approve",
        data="{}",
        content_type="application/json",
    )
    assert withdrawn.status_code == 200
    assert withdrawn.json()["status"] == "cancelled"

    bal_after = emp_client.get("/api/v1/hrms/leave/balance")
    assert bal_after.status_code == 200
    assert Decimal(str(bal_after.json()["available_balance"])) == Decimal("7.00")
    assert bal_after.json()["employee_id"] == str(emp_id)


@pytest.mark.django_db
def test_hrms_rejects_development_identity_header(settings):
    settings.GOOGLE_ALLOWED_DOMAINS = ("example.test",)
    user_id = create_user()
    _seed_employee(user_id)
    response = Client().get("/api/v1/hrms/leave/dashboard", HTTP_X_DEV_USER_ID=str(user_id))
    assert response.status_code == 401

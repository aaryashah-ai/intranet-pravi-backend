"""PostgreSQL integration tests for Phase 1: migration 0003, holidays, ledger, accrual."""

from datetime import date
from decimal import Decimal
import json
from uuid import UUID, uuid4

import pytest

django = pytest.importorskip("django")
from django.db import DatabaseError, connection  # noqa: E402
from ninja.errors import HttpError  # noqa: E402

from apps.common.authentication import AuthenticatedUser  # noqa: E402
from apps.common.db.queries import execute, fetch_all, fetch_one  # noqa: E402
from apps.hrms.services import accrual as accrual_service  # noqa: E402
from apps.hrms.services import holidays as holiday_service  # noqa: E402
from apps.hrms.services import ledger as ledger_service  # noqa: E402
from apps.hrms.services.leave_rules import today_ist  # noqa: E402


def _make_user(*, email: str, name: str, role: str, grant_leave_manage: bool = False) -> AuthenticatedUser:
    user_row = fetch_one(
        """
        INSERT INTO users (email, name, role, is_active)
        VALUES (%s, %s, %s, TRUE)
        RETURNING id, email, name, role
        """,
        (email, name, role),
    )
    user_id = user_row["id"]
    perms: set[str] = set()
    if grant_leave_manage:
        perms |= {"leave.manage", "leave.requests", "leave.approve", "holidays.manage"}
        execute(
            """
            INSERT INTO user_permissions (user_id, permission_id, granted_by)
            SELECT %s, id, %s FROM permissions WHERE key = ANY(%s)
            """,
            (user_id, user_id, list(perms)),
        )
    return AuthenticatedUser(
        id=user_id,
        email=user_row["email"],
        name=user_row["name"],
        role=user_row["role"],
        permissions=frozenset(perms),
    )


def _make_employee(user_id: UUID, *, joined_on: date = date(2025, 1, 1), left_on: date | None = None) -> UUID:
    row = fetch_one(
        """
        INSERT INTO employees (user_id, job_title, joined_on, left_on)
        VALUES (%s, 'Engineer', %s, %s)
        RETURNING id
        """,
        (user_id, joined_on, left_on),
    )
    return row["id"]


@pytest.mark.django_db
def test_holiday_crud_permissions_and_audit():
    day = date(today_ist().year, 1, 26)
    hr = _make_user(email=f"hr-{uuid4()}@pravi.test", name="HR User", role="hr", grant_leave_manage=True)
    emp = _make_user(email=f"emp-{uuid4()}@pravi.test", name="Emp User", role="employee")

    with pytest.raises(HttpError) as exc_info:
        holiday_service.create_holiday(emp, day=day, name="Republic Day")
    assert exc_info.value.status_code == 403

    created = holiday_service.create_holiday(hr, day=day, name="Republic Day")
    assert created["name"] == "Republic Day"

    with pytest.raises(HttpError) as dup_exc:
        holiday_service.create_holiday(hr, day=day, name="Duplicate")
    assert dup_exc.value.status_code == 409

    updated = holiday_service.update_holiday(
        hr, holiday_id=created["id"], day=day, name="Republic Day India"
    )
    assert updated["name"] == "Republic Day India"

    listed = holiday_service.list_holidays(year=day.year)
    assert len(listed) == 1

    holiday_service.delete_holiday(hr, holiday_id=created["id"])
    assert holiday_service.list_holidays(year=day.year) == []

    audits = fetch_all(
        "SELECT action, new_value FROM audit_events WHERE entity = 'holidays' AND entity_id = %s ORDER BY chain_seq",
        (str(created["id"]),),
    )
    assert [a["action"] for a in audits] == ["holiday.created", "holiday.updated", "holiday.deleted"]


@pytest.mark.django_db
def test_ledger_immutability_and_correction_audit():
    hr = _make_user(email=f"hr-{uuid4()}@pravi.test", name="HR Admin", role="hr", grant_leave_manage=True)
    emp_user = _make_user(email=f"emp-{uuid4()}@pravi.test", name="Alice", role="employee")
    emp_id = _make_employee(emp_user.id)

    entry = ledger_service.create_correction(
        hr, employee_id=emp_id, days=Decimal("3.00"), note="Opening adjustment for Alice"
    )
    assert entry["days"] == Decimal("3.00")

    summary = ledger_service.get_balance_summary(emp_user)
    assert summary["available_balance"] == Decimal("3.00")

    # Non-leave.manage user cannot view another employee's ledger or create corrections
    with pytest.raises(HttpError) as forbidden:
        ledger_service.create_correction(emp_user, employee_id=emp_id, days=Decimal("1.00"), note="Self credit")
    assert forbidden.value.status_code == 403

    # Audit log must not contain employee name or free-text note
    audit = fetch_one(
        "SELECT new_value FROM audit_events WHERE entity = 'leave_entries' AND entity_id = %s",
        (str(entry["id"]),),
    )
    payload = audit["new_value"] if isinstance(audit["new_value"], dict) else json.loads(audit["new_value"])
    assert payload["has_note"] is True
    assert "Alice" not in json.dumps(payload)
    assert "Opening adjustment" not in json.dumps(payload)

    # DB trigger blocks UPDATE and DELETE on leave_entries
    with pytest.raises(DatabaseError):
        with connection.cursor() as cursor:
            cursor.execute("UPDATE leave_entries SET days = 99 WHERE id = %s", (entry["id"],))
    with pytest.raises(DatabaseError):
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM leave_entries WHERE id = %s", (entry["id"],))


@pytest.mark.django_db
def test_quarterly_credit_and_year_end_rollover_idempotency():
    hr = _make_user(email=f"hr-{uuid4()}@pravi.test", name="HR", role="hr", grant_leave_manage=True)
    emp_user = _make_user(email=f"emp-{uuid4()}@pravi.test", name="Bob", role="employee")
    emp_id = _make_employee(emp_user.id, joined_on=date(2025, 1, 1))

    # Give Bob 20 days at end of 2026 (28 credited - 8 adjustment)
    for q in ("2026-Q1", "2026-Q2", "2026-Q3", "2026-Q4"):
        res = accrual_service.run_leave_credit(hr, period=q, today=date(2026, 12, 31))
        assert res.created_entries == 1
    # Re-running 2026-Q1 is idempotent (0 created, 1 skipped)
    rerun = accrual_service.run_leave_credit(hr, period="2026-Q1", today=date(2026, 12, 31))
    assert rerun.created_entries == 0
    assert rerun.skipped_entries == 1

    ledger_service.create_correction(hr, employee_id=emp_id, days=Decimal("-8.00"), note="Used 8 days")
    assert ledger_service.get_balance_summary(emp_user)["available_balance"] == Decimal("20.00")

    # Entries are stamped with the real clock. Date them inside 2026, so the result does not depend on the day the test runs.
    with connection.cursor() as cursor:
        cursor.execute("ALTER TABLE leave_entries DISABLE TRIGGER USER")
        cursor.execute("UPDATE leave_entries SET created_at = '2026-12-31'")
        cursor.execute("ALTER TABLE leave_entries ENABLE TRIGGER USER")

    # Rollover 2026 -> 2027: 20 carried becomes 14 + 7 Q1 = 21
    expiry_res, q1_res = accrual_service.run_year_start_rollover(hr, closing_year=2026, today=date(2027, 1, 1))
    assert expiry_res.created_entries == 1
    assert q1_res.created_entries == 1
    assert ledger_service.get_balance_summary(emp_user)["available_balance"] == Decimal("21.00")

    # Re-running rollover is completely idempotent
    expiry_rerun, q1_rerun = accrual_service.run_year_start_rollover(hr, closing_year=2026, today=date(2027, 1, 1))
    assert expiry_rerun.created_entries == 0
    assert q1_rerun.created_entries == 0
    assert ledger_service.get_balance_summary(emp_user)["available_balance"] == Decimal("21.00")

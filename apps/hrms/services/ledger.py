"""Authoritative leave balance and append-only ledger services."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import UUID

from ninja.errors import HttpError

from apps.common.authentication import AuthenticatedUser
from apps.common.authorization import has_permission, require_permission
from apps.common.services.audit import audited_transaction, record_event
from apps.hrms.queries import employees as employee_queries
from apps.hrms.queries import ledger as ledger_queries
from apps.hrms.queries import requests as request_queries
from apps.hrms.queries import settings as settings_queries
from apps.hrms.services.leave_rules import (
    ALLOWED_LEDGER_KINDS,
    LEAVE_MANAGE_PERMISSION,
    birthday_month_is_open,
    quantize_days,
    summarize_ledger,
    today_ist,
)
from apps.people.queries import employees as people_queries


def resolve_target_employee(actor: AuthenticatedUser, *, employee_id: UUID | None = None) -> dict:
    """Resolve target employee while enforcing self-only vs leave.manage access."""
    own_employee = employee_queries.get_employee_by_user_id(actor.id)
    if employee_id is None:
        if own_employee is None:
            raise HttpError(403, "Employee profile required")
        return own_employee

    if own_employee is not None and own_employee["id"] == employee_id:
        return own_employee

    require_permission(actor, LEAVE_MANAGE_PERMISSION)
    row = _get_employee_summary_row(employee_id)
    if row is None:
        raise HttpError(404, "Employee not found")
    return row


def _get_employee_summary_row(employee_id: UUID) -> dict | None:
    from apps.common.db.queries import fetch_one

    return fetch_one(
        """
        SELECT
            e.id,
            e.user_id,
            e.manager_id,
            e.team_id,
            e.joined_on,
            e.left_on,
            u.is_active
        FROM employees AS e
        JOIN users AS u ON u.id = e.user_id
        WHERE e.id = %s
        """,
        (employee_id,),
    )


def get_birthday_leave(employee_id: UUID, *, today: date | None = None) -> dict:
    """This year's birthday leave. The month is shown, never the date of birth."""
    today = today or today_ist()
    birthday = people_queries.get_record(employee_id)["date_of_birth"]
    if birthday is None:
        return {"available": False, "status": "no_date_of_birth", "month": None}
    request = request_queries.get_birthday_request(employee_id, today.year)
    return {
        "available": request is None and birthday_month_is_open(birthday.month, today),
        "status": request["status"] if request else "not_used",
        "month": birthday.month,
    }


def get_balance_summary(actor: AuthenticatedUser, *, employee_id: UUID | None = None) -> dict:
    target = resolve_target_employee(actor, employee_id=employee_id)
    policy = settings_queries.get_employee_leave_settings(target["id"])
    entries = ledger_queries.list_all_ledger_entries_for_summary(target["id"])
    pending_days = ledger_queries.get_employee_pending_days(target["id"])
    summary = summarize_ledger(entries, pending_days=pending_days)

    quarterly_days = int(policy["leave_days_per_quarter"])
    return {
        "employee_id": target["id"],
        "available_balance": summary.available_balance,
        "annual_entitlement": quantize_days(quarterly_days * 4),
        "quarterly_credit_days": quantize_days(quarterly_days),
        "carry_limit": quantize_days(int(policy["leave_carry_limit"])),
        "total_credited": summary.total_credited,
        "total_taken": summary.total_taken,
        "total_expired": summary.total_expired,
        "total_corrections": summary.total_corrections,
        "pending_days": summary.pending_days,
        "remaining_after_pending": summary.remaining_after_pending,
        "birthday_leave": get_birthday_leave(target["id"]),
    }


def list_ledger_entries(
    actor: AuthenticatedUser,
    *,
    employee_id: UUID | None = None,
    year: int | None = None,
    kind: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[dict]:
    if kind is not None and kind not in ALLOWED_LEDGER_KINDS:
        raise HttpError(400, "Invalid ledger entry kind")
    if limit < 1 or limit > 200:
        raise HttpError(400, "limit must be between 1 and 200")
    if offset < 0:
        raise HttpError(400, "offset cannot be negative")

    target = resolve_target_employee(actor, employee_id=employee_id)
    return ledger_queries.list_ledger_entries(
        employee_id=target["id"],
        year=year,
        kind=kind,
        limit=limit,
        offset=offset,
    )


@audited_transaction
def create_correction(
    actor: AuthenticatedUser,
    *,
    employee_id: UUID,
    days: Decimal,
    note: str,
    request_id: UUID | None = None,
) -> dict:
    if not has_permission(actor, LEAVE_MANAGE_PERMISSION):
        raise HttpError(403, "Permission denied")

    cleaned_note = note.strip()
    if not cleaned_note:
        raise HttpError(400, "Correction note is required")

    amount = quantize_days(days)
    if amount == Decimal("0.00"):
        raise HttpError(400, "Correction days cannot be zero")

    employee = employee_queries.get_employee_for_update(employee_id)
    if employee is None:
        raise HttpError(404, "Employee not found")
    if employee["user_id"] == actor.id:
        raise HttpError(403, "Another leave manager must correct your own balance")
    if request_id is not None:
        request = request_queries.get_leave_request_for_update(request_id)
        if request is None or request["employee_id"] != employee_id:
            raise HttpError(400, "The leave request belongs to another employee")

    old_balance = ledger_queries.get_employee_balance(employee_id)
    entry = ledger_queries.insert_correction_entry(
        employee_id=employee_id,
        days=amount,
        note=cleaned_note,
        created_by=actor.id,
        request_id=request_id,
    )
    new_balance = quantize_days(old_balance + amount)

    record_event(
        actor_id=actor.id,
        action="leave_entry.correction_created",
        entity="leave_entries",
        entity_id=entry["id"],
        old_value={"employee_id": str(employee_id), "balance": str(old_balance)},
        new_value={
            "employee_id": str(employee_id),
            "days": str(amount),
            "balance": str(new_balance),
            "has_note": True,
        },
    )
    return entry

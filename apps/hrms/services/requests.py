"""Leave request submission, listing, detail, and idempotent cancellation services."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from django.db import transaction
from ninja.errors import HttpError

from apps.common.authentication import AuthenticatedUser
from apps.common.authorization import has_permission
from apps.common.services.audit import record_event
from apps.hrms.queries import employees as employee_queries
from apps.hrms.queries import holidays as holiday_queries
from apps.hrms.queries import ledger as ledger_queries
from apps.hrms.queries import requests as request_queries
from apps.hrms.services import notifications as notification_service
from apps.hrms.services.leave_rules import (
    ALLOWED_LEAVE_STATUSES,
    LEAVE_MANAGE_PERMISSION,
    UTC,
    calculate_working_days,
    can_cancel_request,
    quantize_days,
    today_ist,
)

MAX_BACKDATE_DAYS = 7


def _resolve_approver_and_escalation(
    employee: dict,
    *,
    today: date,
) -> tuple[UUID, datetime | None]:
    """Determine assigned approver and whether the request escalates immediately."""
    employee_id: UUID = employee["id"]
    manager_id: UUID | None = employee["manager_id"]

    if manager_id is not None and manager_id != employee_id:
        away = employee_queries.is_manager_away_on_date(manager_id, today)
        escalated_at = datetime.now(tz=UTC) if away else None
        return manager_id, escalated_at

    dept_head = employee_queries.get_department_head_for_employee(employee_id)
    if dept_head is not None:
        away = employee_queries.is_manager_away_on_date(dept_head["id"], today)
        escalated_at = datetime.now(tz=UTC) if away else None
        return dept_head["id"], escalated_at

    fallback = employee_queries.find_fallback_leave_manager(employee_id)
    if fallback is not None:
        return fallback["id"], datetime.now(tz=UTC)

    raise HttpError(422, "No eligible approver is configured for your account")


@transaction.atomic
def submit_leave_request(
    actor: AuthenticatedUser,
    *,
    from_day: date,
    to_day: date,
    reason: str,
    cc_employee_ids: Sequence[UUID] = (),
) -> dict:
    """Validate and submit a leave request atomically with per-employee locking."""
    emp_summary = employee_queries.get_employee_by_user_id(actor.id)
    if emp_summary is None:
        raise HttpError(403, "Employee profile required")

    today = today_ist()
    employee = employee_queries.get_employee_for_update(emp_summary["id"])
    if employee is None or not employee["is_active"] or (
        employee["left_on"] is not None and employee["left_on"] < today
    ):
        raise HttpError(403, "Active employee profile required")

    cleaned_reason = reason.strip()
    if not cleaned_reason:
        raise HttpError(400, "Leave reason is required")
    if to_day < from_day:
        raise HttpError(400, "End date cannot be earlier than start date")

    earliest_allowed = max(date(today.year, 1, 1), today - timedelta(days=MAX_BACKDATE_DAYS))
    if from_day < earliest_allowed:
        raise HttpError(400, "Leave start date is outside the allowed backdate window")

    holiday_rows = holiday_queries.list_holidays(from_day=from_day, to_day=to_day)
    holiday_map = {row["day"]: row["name"] for row in holiday_rows}
    breakdown = calculate_working_days(from_day, to_day, holiday_map)
    if breakdown.working_days <= Decimal("0.00"):
        raise HttpError(400, "Selected range contains no working days")

    if request_queries.has_overlapping_request(employee["id"], from_day, to_day):
        raise HttpError(409, "Leave request overlaps an existing pending or approved request")

    available = ledger_queries.get_employee_balance(employee["id"])
    pending = ledger_queries.get_employee_pending_days(employee["id"])
    usable = quantize_days(available - pending)
    if breakdown.working_days > usable:
        raise HttpError(
            422,
            f"Insufficient leave balance: requested {breakdown.working_days} days, available {usable} days",
        )

    deduped_cc: list[UUID] = []
    seen_cc: set[UUID] = {employee["id"]}
    for cc_id in cc_employee_ids:
        if cc_id not in seen_cc:
            seen_cc.add(cc_id)
            deduped_cc.append(cc_id)

    if deduped_cc:
        active_cc = employee_queries.list_active_employees_by_ids(deduped_cc)
        if len(active_cc) != len(deduped_cc):
            raise HttpError(400, "One or more CC recipients are invalid or inactive")

    approver_id, escalated_at = _resolve_approver_and_escalation(employee, today=today)
    created = request_queries.insert_leave_request(
        employee_id=employee["id"],
        from_day=from_day,
        to_day=to_day,
        days=breakdown.working_days,
        reason=cleaned_reason,
        approver_id=approver_id,
        escalated_at=escalated_at,
    )
    if deduped_cc:
        request_queries.insert_leave_request_cc(created["id"], deduped_cc)

    record_event(
        actor_id=actor.id,
        action="leave_request.submitted",
        entity="leave_requests",
        entity_id=created["id"],
        old_value={},
        new_value={
            "employee_id": str(employee["id"]),
            "approver_id": str(approver_id),
            "from_day": from_day.isoformat(),
            "to_day": to_day.isoformat(),
            "days": str(breakdown.working_days),
            "status": "pending",
            "escalated": escalated_at is not None,
            "cc_count": len(deduped_cc),
        },
    )
    notification_service.notify_leave_submitted(actor_user_id=actor.id, request_id=created["id"])
    if escalated_at is not None:
        notification_service.notify_leave_escalated(actor_user_id=actor.id, request_id=created["id"])
    return created


def list_requests(
    actor: AuthenticatedUser,
    *,
    scope: str = "mine",
    status: str | None = None,
    from_day: date | None = None,
    to_day: date | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[dict]:
    if status is not None and status not in ALLOWED_LEAVE_STATUSES:
        raise HttpError(400, "Invalid leave status")
    if limit < 1 or limit > 200:
        raise HttpError(400, "limit must be between 1 and 200")
    if offset < 0:
        raise HttpError(400, "offset cannot be negative")

    if scope == "all":
        if not has_permission(actor, LEAVE_MANAGE_PERMISSION):
            raise HttpError(403, "Permission denied")
        return request_queries.list_leave_requests(
            status=status, from_day=from_day, to_day=to_day, limit=limit, offset=offset
        )

    if scope != "mine":
        raise HttpError(400, "Invalid scope")

    emp = employee_queries.get_employee_by_user_id(actor.id)
    if emp is None:
        raise HttpError(403, "Employee profile required")

    return request_queries.list_leave_requests(
        employee_id=emp["id"],
        status=status,
        from_day=from_day,
        to_day=to_day,
        limit=limit,
        offset=offset,
    )


def get_request_detail(actor: AuthenticatedUser, *, request_id: UUID) -> dict:
    detail = request_queries.get_leave_request_detail(request_id)
    if detail is None:
        raise HttpError(404, "Leave request not found")

    emp = employee_queries.get_employee_by_user_id(actor.id)
    actor_emp_id = emp["id"] if emp is not None else None
    is_owner = actor_emp_id == detail["employee_id"]
    is_approver = actor_emp_id == detail["approver_id"]
    is_cc = actor_emp_id is not None and request_queries.is_cc_recipient(request_id, actor_emp_id)
    is_admin = has_permission(actor, LEAVE_MANAGE_PERMISSION)

    if not (is_owner or is_approver or is_cc or is_admin):
        raise HttpError(403, "Permission denied")

    detail["history"] = request_queries.list_request_audit_history(request_id)
    return detail


@transaction.atomic
def cancel_leave_request(
    actor: AuthenticatedUser,
    *,
    request_id: UUID,
    note: str | None = None,
) -> dict:
    """Cancel a pending or approved leave request, reversing approved leave idempotently."""
    locked = request_queries.get_leave_request_for_update(request_id)
    if locked is None:
        raise HttpError(404, "Leave request not found")

    old_status = locked["status"]
    if old_status in {"rejected", "cancelled"}:
        raise HttpError(409, f"Leave request is already {old_status}")

    emp = employee_queries.get_employee_by_user_id(actor.id)
    actor_emp_id = emp["id"] if emp is not None else None
    today = today_ist()

    if not can_cancel_request(
        actor_employee_id=actor_emp_id,
        actor_permissions=actor.permissions,
        request_employee_id=locked["employee_id"],
        request_status=old_status,
        request_from_day=locked["from_day"],
        today=today,
    ):
        raise HttpError(403, "You are not allowed to cancel this leave request")

    if old_status == "approved":
        employee_queries.get_employee_for_update(locked["employee_id"])

    updated = request_queries.mark_request_cancelled(request_id)

    reversal_entry_id: UUID | None = None
    if old_status == "approved" and not ledger_queries.has_cancellation_reversal(request_id):
        reversal_days = quantize_days(locked["days"])
        reversal = ledger_queries.insert_correction_entry(
            employee_id=locked["employee_id"],
            days=reversal_days,
            note="Cancellation reversal",
            created_by=actor.id,
            request_id=request_id,
        )
        reversal_entry_id = reversal["id"]
        record_event(
            actor_id=actor.id,
            action="leave_entry.cancellation_reversed",
            entity="leave_entries",
            entity_id=reversal["id"],
            old_value={},
            new_value={
                "employee_id": str(locked["employee_id"]),
                "request_id": str(request_id),
                "days": str(reversal_days),
            },
        )

    cleaned_note = note.strip() if note else ""
    record_event(
        actor_id=actor.id,
        action="leave_request.cancelled",
        entity="leave_requests",
        entity_id=request_id,
        old_value={"status": old_status},
        new_value={
            "status": "cancelled",
            "has_note": bool(cleaned_note),
            "reversed": reversal_entry_id is not None,
        },
    )
    notification_service.notify_leave_decision(
        actor_user_id=actor.id,
        request_id=request_id,
        decision="cancelled",
    )
    return updated

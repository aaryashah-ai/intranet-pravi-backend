"""Leave request submission, listing, detail, and idempotent cancellation services."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from uuid import UUID

from ninja.errors import HttpError

from apps.common.authentication import AuthenticatedUser
from apps.common.authorization import has_permission, require_permission
from apps.common.db.rls import rls_context
from apps.common.services.audit import audited_transaction, record_event
from apps.hrms.queries import employees as employee_queries
from apps.hrms.queries import holidays as holiday_queries
from apps.hrms.queries import ledger as ledger_queries
from apps.hrms.queries import requests as request_queries
from apps.hrms.services import notifications as notification_service
from apps.hrms.services.approver import resolve_approver
from apps.hrms.services.documents import attach_documents
from apps.hrms.services.leave_rules import (
    ALLOWED_LEAVE_STATUSES,
    ANNUAL_LEAVE,
    BIRTHDAY_LEAVE,
    FULL_DAY,
    LEAVE_MANAGE_PERMISSION,
    calculate_working_days,
    birthday_in,
    can_cancel_request,
    earliest_leave_start,
    quantize_days,
    today_ist,
)
from apps.people.queries import employees as people_queries

MAX_REQUEST_SPAN_DAYS = 366


def days_off(employee_id: UUID | None, from_day: date, to_day: date) -> dict[date, str]:
    """Days that leave does not have to cover: company holidays and the employee's own credited birthday."""
    names = {row["day"]: row["name"] for row in holiday_queries.list_holidays(from_day=from_day, to_day=to_day)}
    if employee_id is not None:
        names |= {day: "Your birthday" for day in
                  request_queries.list_credited_birthdays(employee_id, from_day, to_day) if day not in names}
    return names


@audited_transaction
def submit_leave_request(
    actor: AuthenticatedUser,
    *,
    from_day: date,
    to_day: date,
    day_part: str = FULL_DAY,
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
    if day_part != FULL_DAY and from_day != to_day:
        raise HttpError(400, "Half-day leave is for one day")

    if (to_day - from_day).days > MAX_REQUEST_SPAN_DAYS:
        raise HttpError(400, "Leave range cannot exceed 366 days")

    if from_day < earliest_leave_start(today):
        raise HttpError(400, "Leave start date is outside the allowed backdate window")

    breakdown = calculate_working_days(from_day, to_day, days_off(employee["id"], from_day, to_day), day_part)
    if breakdown.working_days <= Decimal("0.00"):
        raise HttpError(400, "Selected range contains no working days")

    if request_queries.has_overlapping_request(employee["id"], from_day, to_day, day_part):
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

    approver_id, escalated_at = resolve_approver(employee, today=today)
    created = request_queries.insert_leave_request(
        employee_id=employee["id"],
        from_day=from_day,
        to_day=to_day,
        day_part=day_part,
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
            "day_part": day_part,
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
    employee_id: UUID | None = None,
    status: str | None = None,
    leave_type: str | None = None,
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
    elif scope == "mine":
        if employee_id is not None:
            raise HttpError(400, "employee_id needs scope=team or scope=all")
        emp = employee_queries.get_employee_by_user_id(actor.id)
        if emp is None:
            raise HttpError(403, "Employee profile required")
        employee_id = emp["id"]
    elif scope != "team":
        raise HttpError(400, "Invalid scope")

    with rls_context(actor.id):
        rows = request_queries.list_leave_requests(
            employee_id=employee_id,
            managed_only=scope == "team",
            status=status,
            leave_type=leave_type,
            from_day=from_day,
            to_day=to_day,
            limit=limit,
            offset=offset,
        )
        return attach_documents(actor, rows)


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
    # A request can go to HR while the manager is away. The manager can still read it.
    is_manager = actor_emp_id is not None and employee_queries.is_manager_of(actor_emp_id, detail["employee_id"])

    if not (is_owner or is_approver or is_cc or is_admin or is_manager):
        raise HttpError(403, "Permission denied")

    detail, = attach_documents(actor, [detail])
    if not (is_owner or is_approver or is_admin or is_manager):
        # Copied colleagues need the dates and status. Reasons can hold health or family details.
        return {**detail, "reason": None, "decision_note": None, "history": []}
    detail["history"] = request_queries.list_request_audit_history(request_id)
    return detail


@audited_transaction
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

    if locked["leave_type"] == BIRTHDAY_LEAVE and actor_emp_id == locked["employee_id"]:
        raise HttpError(403, "Only someone else with leave management access can take back birthday leave")

    refund = old_status == "approved" and locked["leave_type"] == ANNUAL_LEAVE
    if refund:
        employee_queries.get_employee_for_update(locked["employee_id"])

    updated = request_queries.mark_request_cancelled(request_id)

    reversal_entry_id: UUID | None = None
    if refund:
        reversal_days = quantize_days(locked["days"])
        # The row lock and the final 'cancelled' status allow this once; a unique index backs that up.
        reversal = ledger_queries.insert_correction_entry(
            reversal_of=request_id,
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


@audited_transaction
def credit_birthday_leave(actor: AuthenticatedUser, *, employee_id: UUID, year: int | None = None) -> dict:
    """Give an employee their exact birthday off. It needs no approval and never touches the balance."""
    require_permission(actor, LEAVE_MANAGE_PERMISSION)
    today = today_ist()
    year = year or today.year
    if year not in (today.year, today.year + 1):
        raise HttpError(400, "Credit birthday leave for this year or the next")
    own = employee_queries.get_employee_by_user_id(actor.id)
    if own is not None and own["id"] == employee_id:
        raise HttpError(403, "Someone else with leave management access must credit your birthday leave")
    employee = employee_queries.get_employee_for_update(employee_id)
    if employee is None:
        raise HttpError(404, "Employee not found")
    date_of_birth = people_queries.get_record(employee_id)["date_of_birth"]
    if date_of_birth is None:
        raise HttpError(422, "This employee has no date of birth on record")
    day = birthday_in(year, date_of_birth)
    if not employee["is_active"] or day < employee["joined_on"] or (employee["left_on"] and day > employee["left_on"]):
        raise HttpError(422, "This employee does not work here on that day")
    if request_queries.list_credited_birthdays(employee_id, date(year, 1, 1), date(year, 12, 31)):
        raise HttpError(409, "Birthday leave is already credited for this year")
    if calculate_working_days(day, day, days_off(None, day, day)).working_days == 0:
        raise HttpError(422, f"The birthday is {day.isoformat()}, which is already a weekend or holiday")
    if request_queries.has_overlapping_request(employee_id, day, day):
        raise HttpError(409, "This employee already has leave on their birthday. Cancel that leave first")

    # Every request names an approver. Someone without an employee record uses the employee's usual one.
    approver_id = own["id"] if own is not None else resolve_approver(employee, today=today)[0]
    created = request_queries.insert_birthday_leave(
        employee_id=employee_id, day=day, approver_id=approver_id, credited_by=actor.id)
    record_event(
        actor_id=actor.id,
        action="leave_request.birthday_credited",
        entity="leave_requests",
        entity_id=created["id"],
        old_value={},
        new_value={"employee_id": str(employee_id), "year": year, "status": "approved"},
    )
    notification_service.notify_birthday_credited(actor_user_id=actor.id, request_id=created["id"])
    return created

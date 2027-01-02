"""Leave approval and rejection workflows with concurrency locking and self-approval denial."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import UUID

from ninja.errors import HttpError

from apps.common.authentication import AuthenticatedUser
from apps.common.authorization import has_permission
from apps.common.services.audit import audited_transaction, record_event
from apps.hrms.queries import employees as employee_queries
from apps.hrms.queries import ledger as ledger_queries
from apps.hrms.queries import requests as request_queries
from apps.hrms.services import notifications as notification_service
from apps.hrms.services.leave_rules import (
    ALLOWED_LEAVE_STATUSES,
    FULL_DAY,
    LEAVE_APPROVE_PERMISSION,
    calculate_working_days,
    can_decide_request,
    quantize_days,
    today_ist,
    unpaid_part,
)
from apps.hrms.services.requests import attach_details, days_off, take_from_balance
from apps.people.queries.team_settings import get_saturdays_off


def _is_approver_active(locked_request: dict) -> bool:
    if not locked_request["approver_is_active"]:
        return False
    left_on = locked_request["approver_left_on"]
    return left_on is None or left_on >= today_ist()


def list_approval_queue(
    actor: AuthenticatedUser,
    *,
    status: str | None = "pending",
    limit: int = 50,
    offset: int = 0,
) -> list[dict]:
    if status is not None and status not in ALLOWED_LEAVE_STATUSES:
        raise HttpError(400, "Invalid leave status")
    if limit < 1 or limit > 200:
        raise HttpError(400, "limit must be between 1 and 200")
    if offset < 0:
        raise HttpError(400, "offset cannot be negative")

    emp = employee_queries.get_employee_by_user_id(actor.id)
    actor_emp_id = emp["id"] if emp is not None else None
    include_escalated = has_permission(actor, LEAVE_APPROVE_PERMISSION)

    if actor_emp_id is None and not include_escalated:
        return []

    rows = request_queries.list_approval_queue(
        approver_employee_id=actor_emp_id,
        include_escalated=include_escalated,
        exclude_employee_id=actor_emp_id,
        status=status,
        limit=limit,
        offset=offset,
    )
    return attach_details(actor, rows)


def get_approval_detail(actor: AuthenticatedUser, *, request_id: UUID) -> dict:
    detail = request_queries.get_leave_request_detail(request_id)
    if detail is None:
        raise HttpError(404, "Leave request not found")

    emp = employee_queries.get_employee_by_user_id(actor.id)
    actor_emp_id = emp["id"] if emp is not None else None
    is_assigned = actor_emp_id is not None and (
        actor_emp_id == detail["approver_id"] or request_queries.decides_withdrawal(request_id, actor_emp_id))
    is_hr_manager = has_permission(actor, LEAVE_APPROVE_PERMISSION)

    if not (is_assigned or is_hr_manager):
        raise HttpError(403, "Permission denied")

    detail, = attach_details(actor, [detail])
    detail["applicant_available_balance"] = ledger_queries.get_employee_balance(
        detail["employee_id"], leave_type_id=detail["leave_type_id"])
    detail["history"] = request_queries.list_request_audit_history(request_id)
    return detail


def _part(leave: dict, from_day: date, to_day: date, day_part: str = FULL_DAY) -> dict:
    """The days and halves when only from_day to to_day of a request, or half of a day, are approved."""
    if leave["day_part"] != FULL_DAY or not leave["from_day"] <= from_day <= to_day <= leave["to_day"]:
        raise HttpError(400, "Choose days inside this request")
    # Someone who asked to start or end at midday does not get more than that.
    starts, ends = leave["starts_midday"] and from_day == leave["from_day"], leave["ends_midday"] and to_day == leave["to_day"]
    halves = {"day_part": FULL_DAY, "starts_midday": starts, "ends_midday": ends}
    if from_day == to_day and (starts or ends):
        halves = {"day_part": "second_half" if starts else "first_half", "starts_midday": False, "ends_midday": False}
    if day_part != FULL_DAY:
        if (leave["from_day"], leave["to_day"]) != (from_day, to_day) or from_day != to_day:
            raise HttpError(400, "Only a request for one full day can be approved as half of it")
        halves = {"day_part": day_part, "starts_midday": False, "ends_midday": False}
    days = calculate_working_days(from_day, to_day, days_off(leave["employee_id"], from_day, to_day), **halves,
                                  saturdays_off=get_saturdays_off()).working_days
    if days <= 0:
        raise HttpError(400, "There are no working days in that part")
    return {"from_day": from_day, "to_day": to_day, **halves, "days": min(days, leave["days"])}


def preview_part(actor: AuthenticatedUser, *, request_id: UUID, from_day: date, to_day: date, day_part: str = FULL_DAY) -> dict:
    leave = get_approval_detail(actor, request_id=request_id)
    if leave["status"] != "pending":
        raise HttpError(409, f"Leave request is already {leave['status']}")
    days = _part(leave, from_day, to_day, day_part)["days"]
    # The balance pays the first days, also when there are fewer of them.
    return {"working_days": days, "unpaid_days": unpaid_part(days, leave["days"] - leave["unpaid_days"])}


@audited_transaction
def approve_leave_request(
    actor: AuthenticatedUser,
    *,
    request_id: UUID,
    decision_note: str | None = None,
    from_day: date | None = None,
    to_day: date | None = None,
    day_part: str = FULL_DAY,
) -> dict:
    """Approve a pending leave request atomically, locking employee balance against double-spend.

    With from_day and to_day only that part is approved. The other days are refused, so the note has to say why.
    """
    locked = request_queries.get_leave_request_for_update(request_id)
    if locked is None:
        raise HttpError(404, "Leave request not found")

    if locked["status"] != "pending":
        raise HttpError(409, f"Cannot approve request in '{locked['status']}' status")

    emp = employee_queries.get_employee_by_user_id(actor.id)
    actor_emp_id = emp["id"] if emp is not None else None

    if not can_decide_request(
        actor_employee_id=actor_emp_id,
        actor_permissions=actor.permissions,
        request_employee_id=locked["employee_id"],
        request_approver_id=locked["approver_id"],
        request_escalated_at=locked["escalated_at"],
        approver_is_active=_is_approver_active(locked),
    ):
        raise HttpError(403, "You are not authorized to approve this leave request")

    cleaned_note = (decision_note or "").strip() or None
    if (from_day is None) != (to_day is None):
        raise HttpError(400, "Choose the first and the last day to approve")
    asked = {field: locked[field] for field in ("from_day", "to_day", "days")}
    part = None
    if from_day is not None and ((from_day, to_day) != (locked["from_day"], locked["to_day"]) or day_part != FULL_DAY):
        part = _part(locked, from_day, to_day, day_part)
        if part["days"] == locked["days"]:
            raise HttpError(400, "Those are all the working days of this request. Approve all of it instead")
        if cleaned_note is None:
            raise HttpError(400, "Say why the other days are not approved")

    # Lock the applicant employee row so concurrent approvals serialize on the balance and the debit.
    employee_queries.get_employee_for_update(locked["employee_id"])
    if part is not None:
        request_queries.keep_part(request_id, **part)
    request_queries.recount_unpaid(locked["employee_id"])
    locked = request_queries.get_leave_request_for_update(request_id)
    requested_days = quantize_days(locked["days"])
    updated = request_queries.mark_request_approved(
        request_id,
        decided_by=actor.id,
        decision_note=cleaned_note,
    )

    record_event(
        actor_id=actor.id,
        action="leave_request.approved",
        entity="leave_requests",
        entity_id=request_id,
        old_value={"status": "pending"},
        new_value={
            "status": "approved",
            "days": str(requested_days),
            "unpaid_days": str(locked["unpaid_days"]),
            "has_note": bool(cleaned_note),
            **({"asked": {field: str(value) for field, value in asked.items()},
                "from_day": from_day.isoformat(), "to_day": to_day.isoformat()} if part is not None else {}),
        },
    )
    take_from_balance(actor, locked)
    notification_service.notify_leave_decision(
        actor_user_id=actor.id,
        request_id=request_id,
        decision="approved",
    )
    return updated


@audited_transaction
def reject_leave_request(
    actor: AuthenticatedUser,
    *,
    request_id: UUID,
    decision_note: str,
) -> dict:
    """Reject a pending leave request with a mandatory decision note."""
    cleaned_note = decision_note.strip()
    if not cleaned_note:
        raise HttpError(400, "Rejection reason is required")

    locked = request_queries.get_leave_request_for_update(request_id)
    if locked is None:
        raise HttpError(404, "Leave request not found")

    if locked["status"] != "pending":
        raise HttpError(409, f"Cannot reject request in '{locked['status']}' status")

    emp = employee_queries.get_employee_by_user_id(actor.id)
    actor_emp_id = emp["id"] if emp is not None else None

    if not can_decide_request(
        actor_employee_id=actor_emp_id,
        actor_permissions=actor.permissions,
        request_employee_id=locked["employee_id"],
        request_approver_id=locked["approver_id"],
        request_escalated_at=locked["escalated_at"],
        approver_is_active=_is_approver_active(locked),
    ):
        raise HttpError(403, "You are not authorized to reject this leave request")

    updated = request_queries.mark_request_rejected(
        request_id,
        decided_by=actor.id,
        decision_note=cleaned_note,
    )
    employee_queries.get_employee_for_update(locked["employee_id"])
    request_queries.recount_unpaid(locked["employee_id"])  # Other waiting requests can use these days.
    record_event(
        actor_id=actor.id,
        action="leave_request.rejected",
        entity="leave_requests",
        entity_id=request_id,
        old_value={"status": "pending"},
        new_value={"status": "rejected", "has_note": True},
    )
    notification_service.notify_leave_decision(
        actor_user_id=actor.id,
        request_id=request_id,
        decision="rejected",
    )
    return updated

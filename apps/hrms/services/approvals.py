"""Leave approval and rejection workflows with concurrency locking and self-approval denial."""

from __future__ import annotations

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
    LEAVE_APPROVE_PERMISSION,
    can_decide_request,
    quantize_days,
    today_ist,
)
from apps.hrms.services.requests import attach_details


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
    detail["applicant_available_balance"] = ledger_queries.get_employee_balance(detail["employee_id"])
    detail["history"] = request_queries.list_request_audit_history(request_id)
    return detail


@audited_transaction
def approve_leave_request(
    actor: AuthenticatedUser,
    *,
    request_id: UUID,
    decision_note: str | None = None,
) -> dict:
    """Approve a pending leave request atomically, locking employee balance against double-spend."""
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

    requested_days = quantize_days(locked["days"])
    # Lock the applicant employee row so concurrent approvals serialize on balance check + debit.
    employee_queries.get_employee_for_update(locked["employee_id"])
    available_balance = ledger_queries.get_employee_balance(locked["employee_id"])
    if available_balance < requested_days:
        raise HttpError(
            422,
            f"Insufficient leave balance at approval: available {available_balance}, required {requested_days}",
        )

    cleaned_note = decision_note.strip() if decision_note else None
    updated = request_queries.mark_request_approved(
        request_id,
        decided_by=actor.id,
        decision_note=cleaned_note,
    )

    debit_days = quantize_days(-requested_days)
    ledger_entry = ledger_queries.insert_leave_taken_if_absent(
        employee_id=locked["employee_id"],
        days=debit_days,
        request_id=request_id,
        note=f"Approved leave ({locked['from_day'].isoformat()} to {locked['to_day'].isoformat()})",
        created_by=actor.id,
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
            "has_note": bool(cleaned_note),
        },
    )
    if ledger_entry is not None:
        record_event(
            actor_id=actor.id,
            action="leave_entry.leave_taken",
            entity="leave_entries",
            entity_id=ledger_entry["id"],
            old_value={},
            new_value={
                "employee_id": str(locked["employee_id"]),
                "request_id": str(request_id),
                "days": str(debit_days),
            },
        )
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

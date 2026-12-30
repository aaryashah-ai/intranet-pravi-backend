"""Withdrawing approved leave: the applicant asks, and someone else decides. The leave counts until then."""

from __future__ import annotations

from uuid import UUID

from ninja.errors import HttpError

from apps.common.authentication import AuthenticatedUser
from apps.common.services.audit import audited_transaction, record_event
from apps.hrms.queries import employees as employee_queries
from apps.hrms.queries import requests as request_queries
from apps.hrms.queries import withdrawals as queries
from apps.hrms.services import notifications
from apps.hrms.services.approver import resolve_approver
from apps.hrms.services.leave_rules import ANNUAL_LEAVE, can_decide_request, needs_no_approval, today_ist
from apps.hrms.services.requests import attach_details, take_back


@audited_transaction
def ask_to_withdraw(actor: AuthenticatedUser, *, request_id: UUID, reason: str) -> dict:
    leave = request_queries.get_leave_request_for_update(request_id)
    if leave is None:
        raise HttpError(404, "Leave request not found")
    employee = employee_queries.get_employee_by_user_id(actor.id)
    if employee is None or employee["id"] != leave["employee_id"]:
        raise HttpError(403, "Only the applicant can ask to withdraw their leave")
    if leave["leave_type"] != ANNUAL_LEAVE:
        raise HttpError(403, "Ask HR to take back this day off")
    if leave["status"] != "approved":
        raise HttpError(409, "This request still waits, so it can be withdrawn at once" if leave["status"] == "pending"
                        else f"Leave request is already {leave['status']}")
    if needs_no_approval(actor.role):
        raise HttpError(409, "Your leave needs no approval, so you can withdraw it at once")
    today = today_ist()
    if leave["from_day"] <= today:
        raise HttpError(409, "This leave has already started. Ask HR to take it back")
    cleaned_reason = reason.strip()
    if not cleaned_reason:
        raise HttpError(400, "A reason is required")
    if queries.is_waiting(request_id):
        raise HttpError(409, "A withdrawal is already waiting for this leave")

    approver_id, escalated_at = resolve_approver(employee, today=today)
    created = queries.insert_withdrawal(
        request_id=request_id, reason=cleaned_reason, approver_id=approver_id, escalated_at=escalated_at)
    record_event(
        actor_id=actor.id, action="leave_request.withdrawal_requested", entity="leave_requests", entity_id=request_id,
        old_value={}, new_value={"withdrawal_id": str(created["id"]), "approver_id": str(approver_id),
                                 "escalated": escalated_at is not None})
    notifications.notify_withdrawal_requested(actor_user_id=actor.id, request_id=request_id, withdrawal_id=created["id"])
    if escalated_at is not None:
        notifications.notify_leave_escalated(actor_user_id=actor.id, request_id=request_id, withdrawal_id=created["id"])
    return _current(actor, request_id)


def approve_withdrawal(actor: AuthenticatedUser, *, withdrawal_id: UUID, note: str | None = None) -> dict:
    return _decide(actor, withdrawal_id, "approved", (note or "").strip() or None)


def reject_withdrawal(actor: AuthenticatedUser, *, withdrawal_id: UUID, note: str) -> dict:
    cleaned_note = note.strip()
    if not cleaned_note:
        raise HttpError(400, "Rejection reason is required")
    return _decide(actor, withdrawal_id, "rejected", cleaned_note)


@audited_transaction
def _decide(actor: AuthenticatedUser, withdrawal_id: UUID, status: str, note: str | None) -> dict:
    request_id = queries.get_request_id(withdrawal_id)
    # The leave is always locked before its withdrawal, as when HR takes leave back.
    leave = request_id and request_queries.get_leave_request_for_update(request_id)
    withdrawal = leave and queries.lock_withdrawal(withdrawal_id)
    if not withdrawal:
        raise HttpError(404, "Withdrawal not found")
    if withdrawal["status"] != "pending":
        raise HttpError(409, f"This withdrawal is already {withdrawal['status']}")
    employee = employee_queries.get_employee_by_user_id(actor.id)
    left_on = withdrawal["approver_left_on"]
    if not can_decide_request(
        actor_employee_id=employee["id"] if employee is not None else None,
        actor_permissions=actor.permissions,
        request_employee_id=leave["employee_id"],
        request_approver_id=withdrawal["approver_id"],
        request_escalated_at=withdrawal["escalated_at"],
        approver_is_active=withdrawal["approver_is_active"] and (left_on is None or left_on >= today_ist()),
    ):
        raise HttpError(403, "You are not authorized to decide this withdrawal")
    if leave["status"] != "approved":
        raise HttpError(409, f"Leave request is already {leave['status']}")

    queries.decide(withdrawal_id, status=status, decided_by=actor.id, note=note)
    record_event(
        actor_id=actor.id, action=f"leave_request.withdrawal_{status}", entity="leave_requests", entity_id=request_id,
        old_value={}, new_value={"withdrawal_id": str(withdrawal_id), "has_note": note is not None})
    if status == "approved":
        take_back(actor, leave)
    notifications.notify_withdrawal_decided(
        actor_user_id=actor.id, request_id=request_id, withdrawal_id=withdrawal_id, decision=status)
    return _current(actor, request_id)


def _current(actor: AuthenticatedUser, request_id: UUID) -> dict:
    leave, = attach_details(actor, [request_queries.get_leave_request_detail(request_id)])
    return leave

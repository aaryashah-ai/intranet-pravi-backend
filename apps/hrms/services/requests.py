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
from apps.hrms.queries import leave_types as type_queries
from apps.people.queries.team_settings import get_saturdays_off
from apps.hrms.queries import holidays as holiday_queries
from apps.hrms.queries import ledger as ledger_queries
from apps.hrms.queries import requests as request_queries
from apps.hrms.queries import withdrawals as withdrawal_queries
from apps.hrms.services import notifications as notification_service
from apps.hrms.services.approver import resolve_approver
from apps.hrms.services.leave_types import requestable
from apps.hrms.services.documents import attach_documents, inspect_documents, save_documents, viewer_of
from apps.hrms.services.leave_rules import (
    ALLOWED_LEAVE_STATUSES,
    ANNUAL_LEAVE,
    FULL_DAY,
    LEAVE_REQUESTS_PERMISSION,
    SPECIAL_LEAVE_NAMES,
    calculate_working_days,
    can_cancel_request,
    may_ask_per_occasion,
    needs_no_approval,
    earliest_leave_start,
    quantize_days,
    today_ist,
    unpaid_part,
)

MAX_REQUEST_SPAN_DAYS = 366


def days_off(employee_id: UUID | None, from_day: date, to_day: date) -> dict[date, str]:
    """Days that leave does not have to cover: company holidays and the employee's own birthday or anniversary leave."""
    names = {row["day"]: row["name"] for row in holiday_queries.list_holidays(from_day=from_day, to_day=to_day)}
    if employee_id is not None:
        names |= {row["day"]: f"Your {SPECIAL_LEAVE_NAMES[row['leave_type']]}" for row in
                  request_queries.list_special_days(employee_id, from_day, to_day) if row["day"] not in names}
    return names


def days_left(employee_id: UUID, leave_type_id: UUID | None) -> Decimal:
    """What a new request can still use: the balance without what waiting requests will take."""
    return quantize_days(ledger_queries.get_employee_balance(employee_id, leave_type_id=leave_type_id)
                         - ledger_queries.get_employee_pending_days(employee_id, leave_type_id=leave_type_id))


def unpaid_days_of(leave_type: dict | None, employee_id: UUID, days: Decimal, from_day: date) -> Decimal:
    """The days that no balance covers. Leave per occasion has none, and only a most number of days each time or year."""
    if leave_type is None or not leave_type["per_occasion"]:
        return unpaid_part(days, days_left(employee_id, leave_type and leave_type["id"]))
    name = leave_type["name"]
    if not may_ask_per_occasion(leave_type["standard"], employee_queries.get_leave_group(employee_id)):
        raise HttpError(400, f"The leave policy does not give you {name}")
    if leave_type["leave_days"] and days > leave_type["leave_days"]:
        raise HttpError(400, f"{name} is at most {leave_type['leave_days'].normalize():f} days at a time")
    if leave_type["year_limit"] is not None:
        left = leave_type["year_limit"] - request_queries.days_of_type(employee_id, leave_type["id"], from_day.year)
        if days > left:
            raise HttpError(400, f"{name} is {leave_type['year_limit'].normalize():f} days a year, and you have "
                                 f"{max(left, Decimal(0)).normalize():f} left")
    return Decimal(0)


def submit_leave_request(actor: AuthenticatedUser, *, uploads: Sequence = (), **values) -> dict:
    """Send a request with its documents: all of it, or nothing. The files are checked before anything is locked."""
    return _submit(actor, documents=inspect_documents(uploads), **values)


@audited_transaction
def _submit(
    actor: AuthenticatedUser,
    *,
    from_day: date,
    to_day: date,
    day_part: str = FULL_DAY,
    starts_midday: bool = False,
    ends_midday: bool = False,
    leave_type_id: UUID | None = None,
    accept_unpaid: Decimal = Decimal(0),
    reason: str,
    cc_employee_ids: Sequence[UUID] = (),
    documents: list[tuple[str, str, bytes]],
) -> dict:
    """Validate and submit a leave request atomically with per-employee locking.

    Days that the balance does not cover are unpaid. accept_unpaid is how many of those the applicant has agreed to.
    Leave of a super admin is approved at once, comes off the balance, and nobody is told.
    """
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
    if (starts_midday or ends_midday) and from_day == to_day:
        raise HttpError(400, "Leave that starts or ends at midday needs more than one day")

    if (to_day - from_day).days > MAX_REQUEST_SPAN_DAYS:
        raise HttpError(400, "Leave range cannot exceed 366 days")

    if from_day < earliest_leave_start(today):
        raise HttpError(400, "Leave start date is outside the allowed backdate window")

    if from_day < employee["joined_on"]:
        raise HttpError(400, "Leave cannot start before the joining date")

    breakdown = calculate_working_days(
        from_day, to_day, days_off(employee["id"], from_day, to_day), day_part, starts_midday, ends_midday, get_saturdays_off())
    halves = {"day_part": day_part, "starts_midday": breakdown.starts_midday, "ends_midday": breakdown.ends_midday}
    if breakdown.working_days <= Decimal("0.00"):
        raise HttpError(400, "Selected range contains no working days")

    if request_queries.has_overlapping_request(employee["id"], from_day, to_day, **halves):
        raise HttpError(409, "Leave request overlaps an existing pending or approved request")

    unpaid = unpaid_days_of(requestable(leave_type_id), employee["id"], breakdown.working_days, from_day)
    if unpaid > accept_unpaid:
        raise HttpError(
            422, f"Insufficient leave balance: {unpaid.normalize():f} of these {breakdown.working_days.normalize():f} days would be unpaid")

    deduped_cc: list[UUID] = []
    seen_cc: set[UUID] = {employee["id"]}
    for cc_id in cc_employee_ids:
        if cc_id not in seen_cc:
            seen_cc.add(cc_id)
            deduped_cc.append(cc_id)

    at_once = needs_no_approval(actor.role)
    if at_once and deduped_cc:
        raise HttpError(400, "Your leave needs no approval and nobody is told about it, so nobody can be copied")
    if deduped_cc:
        active_cc = employee_queries.list_active_employees_by_ids(deduped_cc)
        if len(active_cc) != len(deduped_cc):
            raise HttpError(400, "One or more CC recipients are invalid or inactive")

    approver_id, escalated_at = (None, None) if at_once else resolve_approver(employee, today=today)
    created = request_queries.insert_leave_request(
        employee_id=employee["id"],
        from_day=from_day,
        to_day=to_day,
        **halves,
        days=breakdown.working_days,
        unpaid_days=unpaid,
        leave_type_id=leave_type_id,
        reason=cleaned_reason,
        approver_id=approver_id,
        escalated_at=escalated_at,
        approved_by=actor.id if at_once else None,
    )
    if deduped_cc:
        request_queries.insert_leave_request_cc(created["id"], deduped_cc)
    created["documents"] = save_documents(actor, created["id"], documents)

    record_event(
        actor_id=actor.id,
        action="leave_request.submitted",
        entity="leave_requests",
        entity_id=created["id"],
        old_value={},
        new_value={
            "employee_id": str(employee["id"]),
            "approver_id": str(approver_id) if approver_id is not None else None,
            "from_day": from_day.isoformat(),
            "to_day": to_day.isoformat(),
            **halves,
            "days": str(breakdown.working_days),
            "unpaid_days": str(unpaid),
            **({"leave_type_id": str(leave_type_id)} if leave_type_id is not None else {}),
            "status": created["status"],
            "escalated": escalated_at is not None,
            "cc_count": len(deduped_cc),
        },
    )
    if at_once:
        take_from_balance(actor, created)
        return created
    notification_service.notify_leave_submitted(actor_user_id=actor.id, request_id=created["id"])
    if escalated_at is not None:
        notification_service.notify_leave_escalated(actor_user_id=actor.id, request_id=created["id"])
    return created


def attach_details(actor: AuthenticatedUser, rows: list[dict]) -> list[dict]:
    """Add to each request the documents and the latest withdrawal this person may see."""
    latest = {}
    if rows:
        found = withdrawal_queries.list_latest([row["id"] for row in rows], **viewer_of(actor))
        latest = {row["request_id"]: row for row in found}
    return [{**row, "withdrawal": latest.get(row["id"])} for row in attach_documents(actor, rows)]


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
        if not has_permission(actor, LEAVE_REQUESTS_PERMISSION):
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
        return attach_details(actor, rows)


def get_request_detail(actor: AuthenticatedUser, *, request_id: UUID) -> dict:
    detail = request_queries.get_leave_request_detail(request_id)
    if detail is None:
        raise HttpError(404, "Leave request not found")

    emp = employee_queries.get_employee_by_user_id(actor.id)
    actor_emp_id = emp["id"] if emp is not None else None
    is_owner = actor_emp_id == detail["employee_id"]
    is_approver = actor_emp_id is not None and (
        actor_emp_id == detail["approver_id"] or request_queries.decides_withdrawal(request_id, actor_emp_id))
    is_cc = actor_emp_id is not None and request_queries.is_cc_recipient(request_id, actor_emp_id)
    is_admin = has_permission(actor, LEAVE_REQUESTS_PERMISSION)
    # A request can go to HR while the manager is away. The manager can still read it.
    is_manager = actor_emp_id is not None and employee_queries.is_manager_of(actor_emp_id, detail["employee_id"])

    if not (is_owner or is_approver or is_cc or is_admin or is_manager):
        raise HttpError(403, "Permission denied")

    detail, = attach_details(actor, [detail])
    if not (is_owner or is_approver or is_admin or is_manager):
        # Copied colleagues see the dates, the status and why the leave was asked for. What the approver wrote, the history,
        # the type of leave and the documents stay with those who decide.
        return {**detail, "decision_note": None, "history": [],
                "leave_type_id": None, "leave_type_name": None, "unpaid_days": None}
    detail["history"] = request_queries.list_request_audit_history(request_id)
    return detail


def take_from_balance(actor: AuthenticatedUser, leave: dict) -> None:
    """Take the paid days of approved leave off the balance. The caller has locked the employee."""
    # Leave per occasion has no balance to take from.
    paid = Decimal(0) if type_queries.is_per_occasion(leave["leave_type_id"]) else quantize_days(leave["days"] - leave["unpaid_days"])
    # Without paid days nothing leaves the balance.
    entry = None if paid == 0 else ledger_queries.insert_leave_taken_if_absent(
        employee_id=leave["employee_id"],
        days=-paid,
        request_id=leave["id"],
        note=f"Approved leave ({leave['from_day'].isoformat()} to {leave['to_day'].isoformat()})",
        created_by=actor.id,
        leave_type_id=leave["leave_type_id"],
    )
    request_queries.recount_unpaid(leave["employee_id"])  # Days that were refused are free for other requests.
    if entry is not None:
        record_event(
            actor_id=actor.id,
            action="leave_entry.leave_taken",
            entity="leave_entries",
            entity_id=entry["id"],
            old_value={},
            new_value={"employee_id": str(leave["employee_id"]), "request_id": str(leave["id"]), "days": str(-paid)},
        )


def take_back(actor: AuthenticatedUser, leave: dict, *, note: str | None = None) -> dict:
    """End locked leave and return its days once. The caller has checked who may do this."""
    request_id, old_status = leave["id"], leave["status"]
    uses_balance = leave["leave_type"] == ANNUAL_LEAVE
    if uses_balance:
        employee_queries.get_employee_for_update(leave["employee_id"])
    updated = request_queries.mark_request_cancelled(request_id)
    days = quantize_days(leave["days"] - leave["unpaid_days"])  # Unpaid days never came from the balance.
    refund = uses_balance and old_status == "approved" and days > 0 and not type_queries.is_per_occasion(leave["leave_type_id"])
    if refund:
        # The row lock and the final 'cancelled' status allow this once; a unique index backs that up.
        reversal = ledger_queries.insert_correction_entry(
            reversal_of=request_id,
            employee_id=leave["employee_id"],
            days=days,
            note="Cancellation reversal",
            created_by=actor.id,
            request_id=request_id,
            leave_type_id=leave["leave_type_id"],
        )
        record_event(
            actor_id=actor.id,
            action="leave_entry.cancellation_reversed",
            entity="leave_entries",
            entity_id=reversal["id"],
            old_value={},
            new_value={"employee_id": str(leave["employee_id"]), "request_id": str(request_id), "days": str(days)},
        )
    if uses_balance:
        request_queries.recount_unpaid(leave["employee_id"])  # Other waiting requests can use what came free.
    record_event(
        actor_id=actor.id,
        action="leave_request.cancelled",
        entity="leave_requests",
        entity_id=request_id,
        old_value={"status": old_status},
        new_value={"status": "cancelled", "has_note": bool(note and note.strip()), "reversed": refund},
    )
    return updated


@audited_transaction
def cancel_leave_request(actor: AuthenticatedUser, *, request_id: UUID, note: str | None = None) -> dict:
    """The applicant withdraws a waiting request, or someone with leave.approve takes back another person's leave.

    A super admin also ends their own approved leave before it starts, and nobody is told.
    """
    locked = request_queries.get_leave_request_for_update(request_id)
    if locked is None:
        raise HttpError(404, "Leave request not found")
    if locked["status"] in {"rejected", "cancelled"}:
        raise HttpError(409, f"Leave request is already {locked['status']}")

    emp = employee_queries.get_employee_by_user_id(actor.id)
    is_owner = emp is not None and emp["id"] == locked["employee_id"]
    # A birthday or anniversary day that they took themselves, and that has not come yet.
    own_choice = (is_owner and locked["leave_type"] != ANNUAL_LEAVE and locked["status"] == "approved"
                  and locked["approver_id"] is None and locked["from_day"] > today_ist())
    if is_owner and locked["leave_type"] != ANNUAL_LEAVE and not own_choice:
        name = SPECIAL_LEAVE_NAMES[locked["leave_type"]]
        raise HttpError(403, f"Only someone else with leave management access can take back {name} leave")
    if not can_cancel_request(
        actor_employee_id=emp["id"] if emp is not None else None,
        actor_permissions=actor.permissions,
        request_employee_id=locked["employee_id"],
        request_status=locked["status"],
        leave_type=locked["leave_type"],
        actor_role=actor.role,
        taken_by_self_ahead=own_choice,
    ):
        raise HttpError(403, "This leave is approved. Ask to withdraw it, so your approver can decide" if is_owner
                        else "You are not allowed to cancel this leave request")

    alone = is_owner and needs_no_approval(actor.role)
    if alone and locked["status"] == "approved" and locked["from_day"] <= today_ist():
        raise HttpError(409, "This leave has already started. Ask HR to take it back")

    withdrawal_queries.approve_waiting(request_id, decided_by=actor.id)
    updated = take_back(actor, locked, note=note)
    if not (alone or own_choice) or locked["approver_id"] is not None:  # Someone was asked to decide this, so they need to know.
        notification_service.notify_leave_decision(actor_user_id=actor.id, request_id=request_id, decision="cancelled")
    return updated

"""Keep pending leave requests and withdrawals with the applicant's current approver when reporting lines change."""
from contextlib import contextmanager
from uuid import UUID

from ninja.errors import HttpError

from apps.common.db.queries import fetch_one
from apps.common.services.audit import audited_transaction, record_event
from apps.hrms.queries import employees as employee_queries
from apps.hrms.queries import requests as request_queries
from apps.hrms.queries import withdrawals as withdrawal_queries
from apps.hrms.services import notifications
from apps.hrms.services.approver import resolve_approver
from apps.hrms.services.leave_rules import today_ist


@contextmanager
def _pending_requests_visible():
    # The person changing a manager usually has no leave access of their own. See migration 0011.
    fetch_one("SELECT set_config('app.leave_reassignment', 'on', true) AS value")
    yield
    fetch_one("SELECT set_config('app.leave_reassignment', '', true) AS value")


@audited_transaction
def reassign_pending_requests(*, actor_user_id: UUID) -> int:
    """Also moves waiting withdrawals of approved leave."""
    moved = 0
    with _pending_requests_visible():
        for request in request_queries.lock_pending_requests():
            moved += _move(request, actor_user_id=actor_user_id, request_id=request["id"])
        for withdrawal in withdrawal_queries.lock_waiting():
            moved += _move(withdrawal, actor_user_id=actor_user_id, request_id=withdrawal["request_id"],
                           withdrawal_id=withdrawal["id"])
    return moved


def _move(item: dict, *, actor_user_id: UUID, request_id: UUID, withdrawal_id: UUID | None = None) -> bool:
    """Give a request, or a withdrawal, to the approver the applicant has now. Returns whether that changed."""
    try:
        approver_id, escalated_at = resolve_approver(item["employee"], today=today_ist())
    except HttpError:
        return False  # Nobody else can approve, so it stays where it is.
    if approver_id == item["approver_id"]:
        return False
    if not employee_queries.has_regular_approver(item["employee"]["id"]) \
            and employee_queries.is_active_leave_manager(item["approver_id"]):
        return False  # Any leave manager may decide it, so do not move it between them.
    escalated_at = item["escalated_at"] or escalated_at
    if withdrawal_id is None:
        request_queries.set_approver(request_id, approver_id=approver_id, escalated_at=escalated_at)
    else:
        withdrawal_queries.set_approver(withdrawal_id, approver_id=approver_id, escalated_at=escalated_at)
    record_event(
        actor_id=actor_user_id,
        action="leave_request.reassigned" if withdrawal_id is None else "leave_request.withdrawal_reassigned",
        entity="leave_requests",
        entity_id=request_id,
        old_value={"approver_id": str(item["approver_id"])},
        new_value={"approver_id": str(approver_id), "escalated": escalated_at is not None},
    )
    notifications.notify_leave_reassigned(actor_user_id=actor_user_id, request_id=request_id, withdrawal_id=withdrawal_id)
    return True

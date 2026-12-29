"""Keep pending leave requests with the applicant's current approver when reporting lines change."""
from contextlib import contextmanager
from uuid import UUID

from ninja.errors import HttpError

from apps.common.db.queries import fetch_one
from apps.common.services.audit import audited_transaction, record_event
from apps.hrms.queries import employees as employee_queries
from apps.hrms.queries import requests as request_queries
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
    moved = 0
    with _pending_requests_visible():
        for request in request_queries.lock_pending_requests():
            try:
                approver_id, escalated_at = resolve_approver(request["employee"], today=today_ist())
            except HttpError:
                continue  # Nobody else can approve, so the request stays where it is.
            if approver_id == request["approver_id"]:
                continue
            if not employee_queries.has_regular_approver(request["employee"]["id"]) \
                    and employee_queries.is_active_leave_manager(request["approver_id"]):
                continue  # Any leave manager may decide it, so do not move it between them.
            escalated_at = request["escalated_at"] or escalated_at
            request_queries.set_approver(request["id"], approver_id=approver_id, escalated_at=escalated_at)
            record_event(
                actor_id=actor_user_id,
                action="leave_request.reassigned",
                entity="leave_requests",
                entity_id=request["id"],
                old_value={"approver_id": str(request["approver_id"])},
                new_value={"approver_id": str(approver_id), "escalated": escalated_at is not None},
            )
            notifications.notify_leave_reassigned(actor_user_id=actor_user_id, request_id=request["id"])
            moved += 1
    return moved

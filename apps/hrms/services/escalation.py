"""Idempotent leave escalation service (manager-away + IST working-day SLA)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from apps.common.authentication import AuthenticatedUser
from apps.common.authorization import require_permission
from apps.common.db.queries import fetch_all, fetch_one
from apps.common.services.audit import audited_transaction, record_event
from apps.hrms.queries import employees as employee_queries
from apps.hrms.queries import holidays as holiday_queries
from apps.hrms.queries.settings import TEAM_LEAVE_JOINS, TEAM_LEAVE_NUMBERS
from apps.hrms.services import notifications as notification_service
from apps.hrms.services.reassignment import reassign_pending_requests
from apps.hrms.services.leave_rules import (
    LEAVE_APPROVE_PERMISSION,
    UTC,
    should_escalate,
    to_ist_date,
    today_ist,
)


@dataclass(frozen=True, slots=True)
class EscalationResult:
    checked_count: int
    escalated_count: int
    escalated_request_ids: tuple[UUID, ...]
    escalated_withdrawal_ids: tuple[UUID, ...] = ()


@audited_transaction
def run_escalation_sweep(
    *,
    actor: AuthenticatedUser | None = None,
    actor_user_id: UUID | None = None,
    now: datetime | None = None,
) -> EscalationResult:
    """Escalate pending requests and withdrawals whose manager is away or past their team's escalate_after_days."""
    if actor is not None:
        require_permission(actor, LEAVE_APPROVE_PERMISSION)
        effective_actor_id = actor.id
    elif actor_user_id is not None:
        effective_actor_id = actor_user_id
    else:
        raise ValueError("Either actor or actor_user_id must be provided")

    current_utc = now if now is not None else datetime.now(tz=UTC)
    if current_utc.tzinfo is None:
        current_utc = current_utc.replace(tzinfo=UTC)

    # Also repairs requests left with an earlier manager before reassignment existed.
    reassign_pending_requests(actor_user_id=effective_actor_id)
    requests = _escalate("leave_requests", now=current_utc, actor_id=effective_actor_id)
    withdrawals = _escalate("leave_withdrawals", now=current_utc, actor_id=effective_actor_id)
    return EscalationResult(
        checked_count=requests[0] + withdrawals[0],
        escalated_count=len(requests[1]) + len(withdrawals[1]),
        escalated_request_ids=tuple(requests[1]),
        escalated_withdrawal_ids=tuple(withdrawals[1]),
    )


# Both tables have the same approver and escalation columns. A withdrawal belongs to approved leave.
WAITING = {
    "leave_requests": "leave_requests AS w JOIN leave_requests AS lr ON lr.id = w.id",
    "leave_withdrawals": "leave_withdrawals AS w JOIN leave_requests AS lr ON lr.id = w.request_id",
}


def _escalate(table: str, *, now: datetime, actor_id: UUID) -> tuple[int, list[UUID]]:
    """Returns how many items of this table waited, and the ids that moved to HR."""
    rows = fetch_all(
        f"""
        SELECT w.id, lr.id AS request_id, w.approver_id, w.requested_at, {TEAM_LEAVE_NUMBERS}
        FROM {WAITING[table]}
        JOIN employees AS e ON e.id = lr.employee_id
        {TEAM_LEAVE_JOINS}
        WHERE w.status = 'pending'
          AND w.escalated_at IS NULL
        ORDER BY w.requested_at ASC, w.id ASC
        FOR UPDATE OF w SKIP LOCKED
        """
    )
    if not rows:
        return 0, []

    is_withdrawal = table == "leave_withdrawals"
    today = today_ist(now)
    earliest = min(to_ist_date(row["requested_at"]) for row in rows)
    holidays = {row["day"] for row in holiday_queries.list_holidays(from_day=earliest, to_day=today)}
    escalated: list[UUID] = []
    for row in rows:
        away = employee_queries.is_manager_away_on_date(row["approver_id"], today)
        if not away and not should_escalate(row["requested_at"], now, row["escalate_after_days"], holidays):
            continue
        updated = fetch_one(
            f"UPDATE {table} SET escalated_at = %s WHERE id = %s AND status = 'pending' AND escalated_at IS NULL RETURNING id",
            (now, row["id"]),
        )
        if updated is None:
            continue
        escalated.append(row["id"])
        record_event(
            actor_id=actor_id,
            action="leave_request.withdrawal_escalated" if is_withdrawal else "leave_request.escalated",
            entity="leave_requests",
            entity_id=row["request_id"],
            old_value={"escalated_at": None},
            new_value={
                "escalated_at": now.isoformat(),
                "trigger": "manager_away" if away else "sla_elapsed",
                "approver_id": str(row["approver_id"]),
            },
        )
        notification_service.notify_leave_escalated(
            actor_user_id=actor_id, request_id=row["request_id"], withdrawal_id=row["id"] if is_withdrawal else None)
    return len(rows), escalated

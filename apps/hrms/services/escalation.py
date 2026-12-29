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
    LEAVE_MANAGE_PERMISSION,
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


@audited_transaction
def run_escalation_sweep(
    *,
    actor: AuthenticatedUser | None = None,
    actor_user_id: UUID | None = None,
    now: datetime | None = None,
) -> EscalationResult:
    """Escalate pending requests whose manager is away or past their team's escalate_after_days."""
    if actor is not None:
        require_permission(actor, LEAVE_MANAGE_PERMISSION)
        effective_actor_id = actor.id
    elif actor_user_id is not None:
        effective_actor_id = actor_user_id
    else:
        raise ValueError("Either actor or actor_user_id must be provided")

    current_utc = now if now is not None else datetime.now(tz=UTC)
    if current_utc.tzinfo is None:
        current_utc = current_utc.replace(tzinfo=UTC)
    current_ist_day = today_ist(current_utc)

    # Also repairs requests left with an earlier manager before reassignment existed.
    reassign_pending_requests(actor_user_id=effective_actor_id)
    pending_rows = fetch_all(
        f"""
        SELECT
            lr.id,
            lr.employee_id,
            lr.approver_id,
            lr.requested_at,
            {TEAM_LEAVE_NUMBERS}
        FROM leave_requests AS lr
        JOIN employees AS e ON e.id = lr.employee_id
        {TEAM_LEAVE_JOINS}
        WHERE lr.status = 'pending'
          AND lr.escalated_at IS NULL
        ORDER BY lr.requested_at ASC, lr.id ASC
        FOR UPDATE OF lr SKIP LOCKED
        """
    )
    if not pending_rows:
        return EscalationResult(checked_count=0, escalated_count=0, escalated_request_ids=())

    earliest_ist = min(to_ist_date(r["requested_at"]) for r in pending_rows)
    holiday_rows = holiday_queries.list_holidays(from_day=earliest_ist, to_day=current_ist_day)
    holiday_dates = {row["day"] for row in holiday_rows}

    escalated_ids: list[UUID] = []
    for row in pending_rows:
        away = employee_queries.is_manager_away_on_date(row["approver_id"], current_ist_day)
        sla_breached = should_escalate(
            row["requested_at"],
            current_utc,
            row["escalate_after_days"],
            holiday_dates,
        )
        if not away and not sla_breached:
            continue

        updated = fetch_one(
            """
            UPDATE leave_requests
            SET escalated_at = %s
            WHERE id = %s
              AND status = 'pending'
              AND escalated_at IS NULL
            RETURNING id
            """,
            (current_utc, row["id"]),
        )
        if updated is None:
            continue

        escalated_ids.append(row["id"])
        trigger = "manager_away" if away else "sla_elapsed"
        record_event(
            actor_id=effective_actor_id,
            action="leave_request.escalated",
            entity="leave_requests",
            entity_id=row["id"],
            old_value={"escalated_at": None},
            new_value={
                "escalated_at": current_utc.isoformat(),
                "trigger": trigger,
                "approver_id": str(row["approver_id"]),
            },
        )
        notification_service.notify_leave_escalated(
            actor_user_id=effective_actor_id,
            request_id=row["id"],
        )

    return EscalationResult(
        checked_count=len(pending_rows),
        escalated_count=len(escalated_ids),
        escalated_request_ids=tuple(escalated_ids),
    )

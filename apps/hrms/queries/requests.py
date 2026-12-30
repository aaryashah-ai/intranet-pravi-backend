"""Parameterized SQL queries for leave requests, CC recipients, and request audit history."""

import json
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from apps.common.db.queries import execute, fetch_all, fetch_one


def has_overlapping_request(employee_id: UUID, from_day: date, to_day: date, day_part: str = "full") -> bool:
    """The first and the second half of one day do not overlap. Half-day leave is always for one day."""
    row = fetch_one(
        """
        SELECT 1 AS exists
        FROM leave_requests
        WHERE employee_id = %s
          AND leave_type = 'leave'
          AND status IN ('pending', 'approved')
          AND from_day <= %s
          AND to_day >= %s
          AND NOT (day_part <> 'full' AND %s <> 'full' AND day_part <> %s)
        LIMIT 1
        """,
        (employee_id, to_day, from_day, day_part, day_part),
    )
    return row is not None


def list_credited_birthdays(employee_id: UUID, from_day: date, to_day: date) -> list[date]:
    rows = fetch_all(
        """
        SELECT from_day
        FROM leave_requests
        WHERE employee_id = %s
          AND leave_type = 'birthday'
          AND status = 'approved'
          AND from_day BETWEEN %s AND %s
        """,
        (employee_id, from_day, to_day),
    )
    return [row["from_day"] for row in rows]


def insert_birthday_leave(*, employee_id: UUID, day: date, approver_id: UUID, credited_by: UUID) -> dict:
    return fetch_one(
        """
        INSERT INTO leave_requests (
            employee_id, leave_type, from_day, to_day, days, reason, status, approver_id, decided_by, decided_at
        )
        VALUES (%s, 'birthday', %s, %s, 1, 'Birthday leave', 'approved', %s, %s, now())
        RETURNING
            id, employee_id, leave_type, from_day, to_day, day_part, days, reason, status,
            approver_id, escalated_at, decided_by, decision_note,
            requested_at, decided_at
        """,
        (employee_id, day, day, approver_id, credited_by),
    )


def insert_leave_request(
    *,
    employee_id: UUID,
    from_day: date,
    to_day: date,
    day_part: str,
    days: Decimal,
    reason: str,
    approver_id: UUID,
    escalated_at: datetime | None,
) -> dict:
    row = fetch_one(
        """
        INSERT INTO leave_requests (
            employee_id, from_day, to_day, day_part, days, reason, status, approver_id, escalated_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, 'pending', %s, %s)
        RETURNING
            id, employee_id, leave_type, from_day, to_day, day_part, days, reason, status,
            approver_id, escalated_at, decided_by, decision_note,
            requested_at, decided_at
        """,
        (employee_id, from_day, to_day, day_part, days, reason, approver_id, escalated_at),
    )
    if row is None:
        raise RuntimeError("Failed to insert leave request")
    return row


def insert_leave_request_cc(leave_request_id: UUID, cc_employee_ids: list[UUID]) -> None:
    for cc_id in cc_employee_ids:
        execute(
            """
            INSERT INTO leave_request_cc (leave_request_id, employee_id)
            VALUES (%s, %s)
            ON CONFLICT (leave_request_id, employee_id) DO NOTHING
            """,
            (leave_request_id, cc_id),
        )


def get_leave_request_for_update(request_id: UUID) -> dict | None:
    return fetch_one(
        """
        SELECT
            lr.id,
            lr.employee_id,
            lr.leave_type,
            lr.from_day,
            lr.to_day,
            lr.day_part,
            lr.days,
            lr.reason,
            lr.status,
            lr.approver_id,
            lr.escalated_at,
            lr.decided_by,
            lr.decision_note,
            lr.requested_at,
            lr.decided_at,
            approver_user.is_active AS approver_is_active,
            approver_emp.left_on AS approver_left_on
        FROM leave_requests AS lr
        JOIN employees AS approver_emp ON approver_emp.id = lr.approver_id
        JOIN users AS approver_user ON approver_user.id = approver_emp.user_id
        WHERE lr.id = %s
        FOR UPDATE OF lr
        """,
        (request_id,),
    )


def get_leave_request_detail(request_id: UUID) -> dict | None:
    """Fetch request detail with safe employee/approver display names (no personal contact fields)."""
    row = fetch_one(
        """
        SELECT
            lr.id,
            lr.employee_id,
            emp_user.name AS employee_name,
            emp.job_title AS employee_job_title,
            emp.team_id AS employee_team_id,
            lr.leave_type,
            lr.from_day,
            lr.to_day,
            lr.day_part,
            lr.days,
            lr.reason,
            lr.status,
            lr.approver_id,
            approver_user.name AS approver_name,
            approver_user.is_active AS approver_is_active,
            lr.escalated_at,
            lr.decided_by,
            decider_user.name AS decided_by_name,
            lr.decision_note,
            lr.requested_at,
            lr.decided_at
        FROM leave_requests AS lr
        JOIN employees AS emp ON emp.id = lr.employee_id
        JOIN users AS emp_user ON emp_user.id = emp.user_id
        JOIN employees AS approver ON approver.id = lr.approver_id
        JOIN users AS approver_user ON approver_user.id = approver.user_id
        LEFT JOIN users AS decider_user ON decider_user.id = lr.decided_by
        WHERE lr.id = %s
        """,
        (request_id,),
    )
    if row is None:
        return None

    cc_rows = fetch_all(
        """
        SELECT cc.employee_id, u.name
        FROM leave_request_cc AS cc
        JOIN employees AS e ON e.id = cc.employee_id
        JOIN users AS u ON u.id = e.user_id
        WHERE cc.leave_request_id = %s
        ORDER BY u.name ASC, cc.employee_id ASC
        """,
        (request_id,),
    )
    row["cc_employees"] = cc_rows
    return row


def is_cc_recipient(request_id: UUID, employee_id: UUID) -> bool:
    row = fetch_one(
        """
        SELECT 1 AS exists
        FROM leave_request_cc
        WHERE leave_request_id = %s
          AND employee_id = %s
        LIMIT 1
        """,
        (request_id, employee_id),
    )
    return row is not None


def list_leave_requests(
    *,
    employee_id: UUID | None = None,
    managed_only: bool = False,
    status: str | None = None,
    leave_type: str | None = None,
    from_day: date | None = None,
    to_day: date | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[dict]:
    """Requests, newest first. Credited birthdays are left out unless leave_type asks for them.

    managed_only keeps the people whose leave the viewer manages, and needs rls_context.
    """
    clauses: list[str] = []
    params: list[object] = []

    if employee_id is not None:
        clauses.append("lr.employee_id = %s")
        params.append(employee_id)
    if managed_only:
        clauses.append("lr.employee_id IN (SELECT a.employee_id FROM app_leave_access() AS a WHERE a.access IN ('manager', 'hr'))")
    if status is not None:
        clauses.append("lr.status = %s")
        params.append(status)
    if leave_type is not None:
        clauses.append("lr.leave_type = %s")
        params.append(leave_type)
    else:
        # A credited birthday is not a request. The calendar and the balance show it.
        clauses.append("lr.leave_type <> 'birthday'")
    if from_day is not None:
        clauses.append("lr.to_day >= %s")
        params.append(from_day)
    if to_day is not None:
        clauses.append("lr.from_day <= %s")
        params.append(to_day)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.extend((limit, offset))
    return fetch_all(
        f"""
        SELECT
            lr.id,
            lr.employee_id,
            emp_user.name AS employee_name,
            lr.leave_type,
            lr.from_day,
            lr.to_day,
            lr.day_part,
            lr.days,
            lr.status,
            lr.approver_id,
            approver_user.name AS approver_name,
            lr.escalated_at,
            lr.decided_by,
            decider_user.name AS decided_by_name,
            lr.requested_at,
            lr.decided_at
        FROM leave_requests AS lr
        JOIN employees AS emp ON emp.id = lr.employee_id
        JOIN users AS emp_user ON emp_user.id = emp.user_id
        JOIN employees AS approver ON approver.id = lr.approver_id
        JOIN users AS approver_user ON approver_user.id = approver.user_id
        LEFT JOIN users AS decider_user ON decider_user.id = lr.decided_by
        {where_sql}
        ORDER BY lr.requested_at DESC, lr.id DESC
        LIMIT %s OFFSET %s
        """,
        params,
    )


def list_approval_queue(
    *,
    approver_employee_id: UUID | None,
    include_escalated: bool,
    exclude_employee_id: UUID | None,
    status: str | None = "pending",
    limit: int = 50,
    offset: int = 0,
) -> list[dict]:
    """List approval queue scoped to assigned manager and/or escalated HR queue, never self."""
    scope_clauses: list[str] = []
    params: list[object] = []

    if approver_employee_id is not None:
        scope_clauses.append("lr.approver_id = %s")
        params.append(approver_employee_id)
    if include_escalated:
        scope_clauses.append(
            "(lr.escalated_at IS NOT NULL OR approver_user.is_active = FALSE OR approver.left_on IS NOT NULL)"
        )

    if not scope_clauses:
        return []

    # Credited birthdays never waited for a decision.
    clauses = [f"({' OR '.join(scope_clauses)})", "lr.leave_type = 'leave'"]
    if exclude_employee_id is not None:
        clauses.append("lr.employee_id <> %s")
        params.append(exclude_employee_id)
    if status is not None:
        clauses.append("lr.status = %s")
        params.append(status)

    params.extend((limit, offset))
    return fetch_all(
        f"""
        SELECT
            lr.id,
            lr.employee_id,
            emp_user.name AS employee_name,
            emp.job_title AS employee_job_title,
            lr.leave_type,
            lr.from_day,
            lr.to_day,
            lr.day_part,
            lr.days,
            lr.status,
            lr.approver_id,
            approver_user.name AS approver_name,
            lr.escalated_at,
            lr.decided_by,
            lr.requested_at,
            lr.decided_at
        FROM leave_requests AS lr
        JOIN employees AS emp ON emp.id = lr.employee_id
        JOIN users AS emp_user ON emp_user.id = emp.user_id
        JOIN employees AS approver ON approver.id = lr.approver_id
        JOIN users AS approver_user ON approver_user.id = approver.user_id
        WHERE {' AND '.join(clauses)}
        ORDER BY (lr.escalated_at IS NOT NULL) DESC, lr.requested_at ASC, lr.id ASC
        LIMIT %s OFFSET %s
        """,
        params,
    )


def mark_request_approved(
    request_id: UUID,
    *,
    decided_by: UUID,
    decision_note: str | None,
) -> dict:
    row = fetch_one(
        """
        UPDATE leave_requests
        SET status = 'approved',
            decided_by = %s,
            decision_note = %s,
            decided_at = now()
        WHERE id = %s
          AND status = 'pending'
        RETURNING
            id, employee_id, leave_type, from_day, to_day, day_part, days, reason, status,
            approver_id, escalated_at, decided_by, decision_note,
            requested_at, decided_at
        """,
        (decided_by, decision_note, request_id),
    )
    if row is None:
        raise RuntimeError("Leave request could not be transitioned to approved")
    return row


def mark_request_rejected(
    request_id: UUID,
    *,
    decided_by: UUID,
    decision_note: str,
) -> dict:
    row = fetch_one(
        """
        UPDATE leave_requests
        SET status = 'rejected',
            decided_by = %s,
            decision_note = %s,
            decided_at = now()
        WHERE id = %s
          AND status = 'pending'
        RETURNING
            id, employee_id, leave_type, from_day, to_day, day_part, days, reason, status,
            approver_id, escalated_at, decided_by, decision_note,
            requested_at, decided_at
        """,
        (decided_by, decision_note, request_id),
    )
    if row is None:
        raise RuntimeError("Leave request could not be transitioned to rejected")
    return row


def mark_request_cancelled(request_id: UUID) -> dict:
    row = fetch_one(
        """
        UPDATE leave_requests
        SET status = 'cancelled'
        WHERE id = %s
          AND status IN ('pending', 'approved')
        RETURNING
            id, employee_id, leave_type, from_day, to_day, day_part, days, reason, status,
            approver_id, escalated_at, decided_by, decision_note,
            requested_at, decided_at
        """,
        (request_id,),
    )
    if row is None:
        raise RuntimeError("Leave request could not be transitioned to cancelled")
    return row


def lock_pending_requests() -> list[dict]:
    """Lock every pending request, with the applicant fields needed to choose an approver."""
    rows = fetch_all(
        """
        SELECT lr.id, lr.approver_id, lr.escalated_at, e.id AS employee_id, e.manager_id
        FROM leave_requests AS lr
        JOIN employees AS e ON e.id = lr.employee_id
        WHERE lr.status = 'pending'
        ORDER BY lr.id
        FOR UPDATE OF lr
        """
    )
    return [{**row, "employee": {"id": row["employee_id"], "manager_id": row["manager_id"]}} for row in rows]


def set_approver(request_id: UUID, *, approver_id: UUID, escalated_at: datetime | None) -> None:
    execute(
        "UPDATE leave_requests SET approver_id = %s, escalated_at = %s WHERE id = %s AND status = 'pending'",
        (approver_id, escalated_at, request_id),
    )


def list_request_audit_history(request_id: UUID) -> list[dict]:
    rows = fetch_all(
        """
        SELECT id, actor_id, action, old_value, new_value, at
        FROM audit_events
        WHERE entity = 'leave_requests'
          AND entity_id = %s
        ORDER BY at ASC, chain_seq ASC
        """,
        (str(request_id),),
    )
    # Django returns jsonb from raw cursors as text.
    for row in rows:
        for field in ("old_value", "new_value"):
            if isinstance(row[field], str):
                row[field] = json.loads(row[field])
    return rows

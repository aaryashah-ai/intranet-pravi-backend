"""Parameterized SQL queries for leave requests, CC recipients, and request audit history."""

import json
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from apps.common.db.queries import execute, fetch_all, fetch_one


TYPE_NAME = "(SELECT name FROM leave_types WHERE id = {}.leave_type_id) AS leave_type_name"
# What was asked for is only set when part of it was approved.
RETURNED = f"""id, employee_id, leave_type, leave_type_id, {TYPE_NAME.format("leave_requests")}, from_day, to_day, day_part,
            starts_midday, ends_midday, days, unpaid_days, asked_from_day, asked_to_day, asked_days, reason, status, approver_id, escalated_at, decided_by,
            decision_note, requested_at, decided_at"""
DETAILS = f"""lr.leave_type, lr.leave_type_id, {TYPE_NAME.format("lr")}, lr.unpaid_days, lr.asked_from_day, lr.asked_to_day,
            lr.asked_days"""


def has_overlapping_request(
    employee_id: UUID, from_day: date, to_day: date, *, day_part: str = "full", starts_midday: bool = False, ends_midday: bool = False,
) -> bool:
    """The first and the second half of one day do not overlap, also when one of them belongs to longer leave."""
    row = fetch_one(
        """
        SELECT 1 AS exists
        FROM leave_requests
        WHERE employee_id = %s
          AND leave_type = 'leave'
          AND status IN ('pending', 'approved')
          AND from_day <= %s
          AND to_day >= %s
          -- On a day that both touch, one ends at midday and the other starts then.
          AND NOT (to_day = %s AND (day_part = 'first_half' OR ends_midday) AND %s)
          AND NOT (from_day = %s AND (day_part = 'second_half' OR starts_midday) AND %s)
        LIMIT 1
        """,
        (employee_id, to_day, from_day,
         from_day, day_part == "second_half" or starts_midday, to_day, day_part == "first_half" or ends_midday),
    )
    return row is not None


def has_leave_on(employee_id: UUID, day: date) -> bool:
    """Also for people who credit days but may not see leave requests."""
    return fetch_one("SELECT app_has_leave_on(%s, %s) AS yes", (employee_id, day))["yes"]


def list_special_days(
    employee_id: UUID, from_day: date, to_day: date, *, leave_type: str | None = None, taken_back: bool = False,
) -> list[dict]:
    """Credited birthday and anniversary days, of one kind or of both. taken_back adds those HR took back."""
    return fetch_all(
        """
        SELECT from_day AS day, leave_type
        FROM leave_requests
        WHERE employee_id = %s
          AND leave_type <> 'leave'
          AND (%s::text IS NULL OR leave_type = %s)
          AND (status = 'approved' OR %s)
          AND from_day BETWEEN %s AND %s
        ORDER BY from_day
        """,
        (employee_id, leave_type, leave_type, taken_back, from_day, to_day),
    )


def days_of_type(employee_id: UUID, leave_type_id: UUID, year: int) -> Decimal:
    """The days of one leave type that wait or are approved, of requests that start in this year."""
    return fetch_one("""SELECT COALESCE(SUM(days), 0) AS days FROM leave_requests
        WHERE employee_id = %s AND leave_type_id = %s AND status IN ('pending', 'approved')
          AND EXTRACT(YEAR FROM from_day) = %s""", (employee_id, leave_type_id, year))["days"]


def insert_special_leave(
    *, employee_id: UUID, leave_type: str, reason: str, day: date, approver_id: UUID, credited_by: UUID,
) -> dict:
    return fetch_one(
        f"""
        INSERT INTO leave_requests (
            employee_id, leave_type, from_day, to_day, days, reason, status, approver_id, decided_by, decided_at
        )
        VALUES (%s, %s, %s, %s, 1, %s, 'approved', %s, %s, now())
        RETURNING
            {RETURNED}
        """,
        (employee_id, leave_type, day, day, reason, approver_id, credited_by),
    )


def insert_leave_request(
    *,
    employee_id: UUID,
    from_day: date,
    to_day: date,
    day_part: str,
    starts_midday: bool,
    ends_midday: bool,
    days: Decimal,
    unpaid_days: Decimal,
    leave_type_id: UUID | None,
    reason: str,
    approver_id: UUID | None,
    escalated_at: datetime | None,
    approved_by: UUID | None = None,
) -> dict:
    """With approved_by the leave needs no approval, and there is no approver."""
    row = fetch_one(
        f"""
        INSERT INTO leave_requests (
            employee_id, from_day, to_day, day_part, starts_midday, ends_midday, days, unpaid_days, leave_type_id, reason, status,
            approver_id, escalated_at, decided_by, decided_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, CASE WHEN %s::uuid IS NOT NULL THEN now() END)
        RETURNING
            {RETURNED}
        """,
        (employee_id, from_day, to_day, day_part, starts_midday, ends_midday, days, unpaid_days, leave_type_id, reason,
         "pending" if approved_by is None else "approved", approver_id, escalated_at, approved_by, approved_by),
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
        f"""
        SELECT
            lr.id,
            lr.employee_id,
            {DETAILS},
            lr.from_day,
            lr.to_day,
            lr.day_part, lr.starts_midday, lr.ends_midday,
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
        LEFT JOIN employees AS approver_emp ON approver_emp.id = lr.approver_id
        LEFT JOIN users AS approver_user ON approver_user.id = approver_emp.user_id
        WHERE lr.id = %s
        FOR UPDATE OF lr
        """,
        (request_id,),
    )


def get_leave_request_detail(request_id: UUID) -> dict | None:
    """Fetch request detail with safe employee/approver display names (no personal contact fields)."""
    row = fetch_one(
        f"""
        SELECT
            lr.id,
            lr.employee_id,
            emp_user.name AS employee_name,
            emp.job_title AS employee_job_title,
            emp.team_id AS employee_team_id,
            {DETAILS},
            lr.from_day,
            lr.to_day,
            lr.day_part, lr.starts_midday, lr.ends_midday,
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
        LEFT JOIN employees AS approver ON approver.id = lr.approver_id
        LEFT JOIN users AS approver_user ON approver_user.id = approver.user_id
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


def decides_withdrawal(request_id: UUID, employee_id: UUID) -> bool:
    """Whether this person decides, or decided, a withdrawal of the leave. It can differ from the leave's approver."""
    return fetch_one(
        "SELECT 1 AS yes FROM leave_withdrawals WHERE request_id = %s AND approver_id = %s LIMIT 1",
        (request_id, employee_id),
    ) is not None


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
    """Requests, newest first. Credited birthday and anniversary days are left out unless leave_type asks for them.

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
        # A credited day is not a request. The calendar and the balance show it.
        clauses.append("lr.leave_type = 'leave'")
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
            {DETAILS},
            lr.from_day,
            lr.to_day,
            lr.day_part, lr.starts_midday, lr.ends_midday,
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
        LEFT JOIN employees AS approver ON approver.id = lr.approver_id
        LEFT JOIN users AS approver_user ON approver_user.id = approver.user_id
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
    """What this person decides: their own people's, and escalated ones for HR, never their own.

    Pending also gives approved leave whose withdrawal waits for this person.
    """
    if approver_employee_id is None and not include_escalated:
        return []

    def in_scope(item: str, user: str, employee: str) -> str:
        scopes = []
        if approver_employee_id is not None:
            scopes.append(f"{item}.approver_id = %s")
            params.append(approver_employee_id)
        if include_escalated:
            scopes.append(f"({item}.escalated_at IS NOT NULL OR {user}.is_active = FALSE OR {employee}.left_on IS NOT NULL)")
        return f"({' OR '.join(scopes)})"

    params: list[object] = []
    # Credited birthday and anniversary days never waited for a decision.
    clauses = ["lr.leave_type = 'leave'"]
    scope = in_scope("lr", "approver_user", "approver")
    if status == "pending":
        clauses.append(f"((lr.status = 'pending' AND {scope}) OR {in_scope('w', 'w_user', 'w_approver')})")
    else:
        clauses.append(scope)
        if status is not None:
            clauses.append("lr.status = %s")
            params.append(status)
    if exclude_employee_id is not None:
        clauses.append("lr.employee_id <> %s")
        params.append(exclude_employee_id)

    params.extend((limit, offset))
    return fetch_all(
        f"""
        SELECT
            lr.id,
            lr.employee_id,
            emp_user.name AS employee_name,
            emp.job_title AS employee_job_title,
            {DETAILS},
            lr.from_day,
            lr.to_day,
            lr.day_part, lr.starts_midday, lr.ends_midday,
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
        LEFT JOIN employees AS approver ON approver.id = lr.approver_id
        LEFT JOIN users AS approver_user ON approver_user.id = approver.user_id
        LEFT JOIN leave_withdrawals AS w ON w.request_id = lr.id AND w.status = 'pending'
        LEFT JOIN employees AS w_approver ON w_approver.id = w.approver_id
        LEFT JOIN users AS w_user ON w_user.id = w_approver.user_id
        WHERE {' AND '.join(clauses)}
        ORDER BY (COALESCE(w.escalated_at, lr.escalated_at) IS NOT NULL) DESC,
            COALESCE(w.requested_at, lr.requested_at) ASC, lr.id ASC
        LIMIT %s OFFSET %s
        """,
        params,
    )


def keep_part(
    request_id: UUID, *, from_day: date, to_day: date, day_part: str, starts_midday: bool, ends_midday: bool, days: Decimal,
) -> None:
    """Shorten a waiting request to what will be approved, and remember what was asked for."""
    changed = execute(
        """
        UPDATE leave_requests
        SET asked_from_day = from_day, asked_to_day = to_day, asked_days = days, from_day = %s, to_day = %s, day_part = %s,
            starts_midday = %s, ends_midday = %s, days = %s, unpaid_days = LEAST(unpaid_days, %s)
        WHERE id = %s AND status = 'pending'
        """,
        (from_day, to_day, day_part, starts_midday, ends_midday, days, days, request_id),
    )
    if not changed:
        raise RuntimeError("Leave request could not be shortened")


def recount_unpaid(employee_id: UUID) -> None:
    """Share the balance among this person's waiting requests again. The caller has locked the employee."""
    fetch_one("SELECT app_recount_unpaid(%s)", (employee_id,))


def mark_request_approved(
    request_id: UUID,
    *,
    decided_by: UUID,
    decision_note: str | None,
) -> dict:
    row = fetch_one(
        f"""
        UPDATE leave_requests
        SET status = 'approved',
            decided_by = %s,
            decision_note = %s,
            decided_at = now()
        WHERE id = %s
          AND status = 'pending'
        RETURNING
            {RETURNED}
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
        f"""
        UPDATE leave_requests
        SET status = 'rejected',
            decided_by = %s,
            decision_note = %s,
            decided_at = now()
        WHERE id = %s
          AND status = 'pending'
        RETURNING
            {RETURNED}
        """,
        (decided_by, decision_note, request_id),
    )
    if row is None:
        raise RuntimeError("Leave request could not be transitioned to rejected")
    return row


def mark_request_cancelled(request_id: UUID) -> dict:
    row = fetch_one(
        f"""
        UPDATE leave_requests
        SET status = 'cancelled'
        WHERE id = %s
          AND status IN ('pending', 'approved')
        RETURNING
            {RETURNED}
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

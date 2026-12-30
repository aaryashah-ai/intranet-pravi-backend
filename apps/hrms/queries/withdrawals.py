"""Requests to withdraw approved leave."""

from datetime import datetime
from uuid import UUID

from apps.common.db.queries import execute, fetch_all, fetch_one

COLUMNS = """w.id, w.request_id, w.reason, w.status, w.approver_id, approver_user.name AS approver_name, w.escalated_at,
    w.requested_at, w.decided_by, decider.name AS decided_by_name, w.decided_at, w.decision_note"""


def insert_withdrawal(*, request_id: UUID, reason: str, approver_id: UUID, escalated_at: datetime | None) -> dict:
    return fetch_one(
        """
        INSERT INTO leave_withdrawals (request_id, reason, approver_id, escalated_at)
        VALUES (%s, %s, %s, %s)
        RETURNING id, request_id, status
        """,
        (request_id, reason, approver_id, escalated_at),
    )


def get_request_id(withdrawal_id: UUID) -> UUID | None:
    row = fetch_one("SELECT request_id FROM leave_withdrawals WHERE id = %s", (withdrawal_id,))
    return row and row["request_id"]


def lock_withdrawal(withdrawal_id: UUID) -> dict | None:
    return fetch_one(
        """
        SELECT w.id, w.status, w.approver_id, w.escalated_at,
            u.is_active AS approver_is_active, e.left_on AS approver_left_on
        FROM leave_withdrawals AS w
        JOIN employees AS e ON e.id = w.approver_id
        JOIN users AS u ON u.id = e.user_id
        WHERE w.id = %s
        FOR UPDATE OF w
        """,
        (withdrawal_id,),
    )


def is_waiting(request_id: UUID) -> bool:
    return fetch_one("SELECT 1 AS yes FROM leave_withdrawals WHERE request_id = %s AND status = 'pending'", (request_id,)) is not None


def decide(withdrawal_id: UUID, *, status: str, decided_by: UUID, note: str | None) -> None:
    changed = execute(
        """
        UPDATE leave_withdrawals SET status = %s, decided_by = %s, decided_at = now(), decision_note = %s
        WHERE id = %s AND status = 'pending'
        """,
        (status, decided_by, note, withdrawal_id),
    )
    if not changed:
        raise RuntimeError("The withdrawal could not be decided")


def approve_waiting(request_id: UUID, *, decided_by: UUID) -> None:
    """HR took the leave back directly, which is also the answer to a waiting withdrawal."""
    execute(
        """
        UPDATE leave_withdrawals SET status = 'approved', decided_by = %s, decided_at = now()
        WHERE request_id = %s AND status = 'pending'
        """,
        (decided_by, request_id),
    )


def list_latest(request_ids: list[UUID], *, viewer_employee_id: UUID | None, sees_all: bool) -> list[dict]:
    """The waiting or else the latest withdrawal of each request, for the people who may read its reason. Not copied colleagues.

    Row-level security repeats this rule in migration 0020.
    """
    return fetch_all(
        f"""
        SELECT DISTINCT ON (w.request_id) {COLUMNS}
        FROM leave_withdrawals AS w
        JOIN leave_requests AS r ON r.id = w.request_id
        JOIN employees AS e ON e.id = r.employee_id
        LEFT JOIN teams AS t ON t.id = e.team_id
        JOIN employees AS approver ON approver.id = w.approver_id
        JOIN users AS approver_user ON approver_user.id = approver.user_id
        LEFT JOIN users AS decider ON decider.id = w.decided_by
        WHERE w.request_id = ANY(%s)
          AND (%s OR %s::uuid IN (r.employee_id, r.approver_id, w.approver_id, e.manager_id, t.manager_id))
        ORDER BY w.request_id, w.status = 'pending' DESC, w.requested_at DESC, w.id
        """,
        (request_ids, sees_all, viewer_employee_id),
    )


def lock_waiting() -> list[dict]:
    """Lock every waiting withdrawal, with the applicant fields needed to choose an approver."""
    rows = fetch_all(
        """
        SELECT w.id, w.request_id, w.approver_id, w.escalated_at, e.id AS employee_id, e.manager_id
        FROM leave_withdrawals AS w
        JOIN leave_requests AS r ON r.id = w.request_id
        JOIN employees AS e ON e.id = r.employee_id
        WHERE w.status = 'pending'
        ORDER BY w.id
        FOR UPDATE OF w
        """
    )
    return [{**row, "employee": {"id": row["employee_id"], "manager_id": row["manager_id"]}} for row in rows]


def set_approver(withdrawal_id: UUID, *, approver_id: UUID, escalated_at: datetime | None) -> None:
    execute(
        "UPDATE leave_withdrawals SET approver_id = %s, escalated_at = %s WHERE id = %s AND status = 'pending'",
        (approver_id, escalated_at, withdrawal_id),
    )

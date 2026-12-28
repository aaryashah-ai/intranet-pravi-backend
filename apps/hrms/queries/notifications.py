"""Parameterized SQL queries for portal notifications and transactional outbox writes."""

import json
from uuid import UUID

from apps.common.db.queries import fetch_all, fetch_one


def insert_notification(*, user_id: UUID, kind: str, title: str, link: str) -> dict | None:
    return fetch_one(
        """
        INSERT INTO notifications (user_id, kind, title, link)
        SELECT %s, %s, %s, %s
        WHERE NOT EXISTS (
            SELECT 1
            FROM notifications
            WHERE user_id = %s
              AND kind = %s
              AND link = %s
        )
        RETURNING id, user_id, kind, title, link, read_at, created_at
        """,
        (user_id, kind, title, link, user_id, kind, link),
    )


def list_notifications_for_user(
    user_id: UUID,
    *,
    unread_only: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> list[dict]:
    unread_clause = "AND read_at IS NULL" if unread_only else ""
    return fetch_all(
        f"""
        SELECT id, user_id, kind, title, link, read_at, created_at
        FROM notifications
        WHERE user_id = %s
          {unread_clause}
        ORDER BY created_at DESC, id DESC
        LIMIT %s OFFSET %s
        """,
        (user_id, limit, offset),
    )


def mark_notification_read(notification_id: UUID, *, user_id: UUID) -> dict | None:
    return fetch_one(
        """
        UPDATE notifications
        SET read_at = COALESCE(read_at, now())
        WHERE id = %s
          AND user_id = %s
        RETURNING id, user_id, kind, title, link, read_at, created_at
        """,
        (notification_id, user_id),
    )


def insert_outbox_if_absent(
    *,
    dedupe_key: str,
    created_by: UUID | None,
    channel: str,
    to_email: str,
    cc_emails: list[str],
    subject: str,
    body: str,
    data: dict,
) -> dict | None:
    return fetch_one(
        """
        INSERT INTO email_outbox (
            dedupe_key, application_id, created_by, channel,
            to_email, cc_emails, subject, body, data
        )
        VALUES (%s, NULL, %s, %s, %s, %s::jsonb, %s, %s, %s::jsonb)
        ON CONFLICT (dedupe_key) DO NOTHING
        RETURNING id, dedupe_key, channel, to_email, status, created_at
        """,
        (
            dedupe_key,
            created_by,
            channel,
            to_email,
            json.dumps(cc_emails),
            subject,
            body,
            json.dumps(data),
        ),
    )


def list_leave_manage_recipients() -> list[dict]:
    return fetch_all(
        """
        SELECT DISTINCT u.id, u.email, u.name
        FROM users AS u
        JOIN user_permissions AS up ON up.user_id = u.id
        JOIN permissions AS p ON p.id = up.permission_id
        WHERE p.key = 'leave.manage'
          AND u.is_active = TRUE
        ORDER BY u.id ASC
        """
    )


def get_request_notification_context(request_id: UUID) -> dict | None:
    """Return non-sensitive routing metadata for leave notifications (no private reasons)."""
    row = fetch_one(
        """
        SELECT
            lr.id,
            lr.from_day,
            lr.to_day,
            lr.days,
            lr.status,
            lr.escalated_at,
            emp_user.id AS applicant_user_id,
            emp_user.email AS applicant_email,
            emp_user.name AS applicant_name,
            app_user.id AS approver_user_id,
            app_user.email AS approver_email,
            app_user.name AS approver_name
        FROM leave_requests AS lr
        JOIN employees AS emp ON emp.id = lr.employee_id
        JOIN users AS emp_user ON emp_user.id = emp.user_id
        JOIN employees AS app ON app.id = lr.approver_id
        JOIN users AS app_user ON app_user.id = app.user_id
        WHERE lr.id = %s
        """,
        (request_id,),
    )
    if row is None:
        return None

    row["cc_recipients"] = fetch_all(
        """
        SELECT u.id AS user_id, u.email, u.name
        FROM leave_request_cc AS cc
        JOIN employees AS e ON e.id = cc.employee_id
        JOIN users AS u ON u.id = e.user_id
        WHERE cc.leave_request_id = %s
          AND u.is_active = TRUE
        ORDER BY u.id ASC
        """,
        (request_id,),
    )
    return row

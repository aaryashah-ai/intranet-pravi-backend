"""Parameterized SQL queries for leave policy settings."""

from apps.common.db.queries import fetch_one


def get_leave_settings() -> dict:
    row = fetch_one(
        """
        SELECT
            leave_days_per_quarter,
            leave_carry_limit,
            escalate_after_days
        FROM settings
        WHERE singleton = TRUE
        """
    )
    if row is None:
        raise RuntimeError("Singleton settings row is missing")
    return row

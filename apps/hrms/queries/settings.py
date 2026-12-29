"""Parameterized SQL queries for leave policy settings."""

from uuid import UUID

from apps.common.db.queries import fetch_one

# A team's own number, or the company's where the team has none. Needs employees AS e in the query.
TEAM_LEAVE_NUMBERS = """
    COALESCE(ts.leave_days_per_quarter, s.leave_days_per_quarter) AS leave_days_per_quarter,
    COALESCE(ts.leave_carry_limit, s.leave_carry_limit) AS leave_carry_limit,
    COALESCE(ts.escalate_after_days, s.escalate_after_days) AS escalate_after_days
"""
TEAM_LEAVE_JOINS = "CROSS JOIN settings AS s LEFT JOIN team_settings AS ts ON ts.team_id = e.team_id"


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


def get_employee_leave_settings(employee_id: UUID) -> dict:
    row = fetch_one(
        f"SELECT {TEAM_LEAVE_NUMBERS} FROM employees AS e {TEAM_LEAVE_JOINS} WHERE e.id = %s", (employee_id,)
    )
    if row is None:
        raise RuntimeError("Employee or singleton settings row is missing")
    return row

"""Parameterized SQL queries for leave policy settings."""

from uuid import UUID

from apps.common.db.queries import fetch_one

# A team's own number, or the company's where the team has none. Needs employees AS e in the query.
# The company's leave days depend on the date, so leave_rules.credit_rule gives them.
TEAM_LEAVE_NUMBERS = """
    ts.leave_days AS team_leave_days,
    COALESCE(ts.leave_carry_limit, s.leave_carry_limit) AS leave_carry_limit,
    COALESCE(ts.escalate_after_days, s.escalate_after_days) AS escalate_after_days
"""
TEAM_LEAVE_JOINS = "CROSS JOIN settings AS s LEFT JOIN team_settings AS ts ON ts.team_id = e.team_id"


def get_employee_leave_settings(employee_id: UUID) -> dict:
    row = fetch_one(
        f"SELECT {TEAM_LEAVE_NUMBERS} FROM employees AS e {TEAM_LEAVE_JOINS} WHERE e.id = %s", (employee_id,)
    )
    if row is None:
        raise RuntimeError("Employee or singleton settings row is missing")
    return row

"""Leave of other people. Always read through the database functions that apply the team rules."""

from datetime import date
from uuid import UUID

from apps.common.db.queries import fetch_all


def list_visible_leave(*, from_day: date, to_day: date, team_id: UUID | None = None) -> list[dict]:
    """Needs rls_context. Values the viewer may not see are already NULL."""
    return fetch_all(
        """
        SELECT id, employee_id, employee_name, job_title, team_id, leave_type, leave_type_name, from_day, to_day, day_part,
            starts_midday, ends_midday, days, unpaid_days, status, access, working
        FROM app_visible_leave(%s, %s)
        WHERE %s::uuid IS NULL OR team_id = %s
        ORDER BY from_day ASC NULLS FIRST, employee_name ASC, id ASC
        """,
        (from_day, to_day, team_id, team_id),
    )


def list_visible_people(*, today: date, team_id: UUID | None = None) -> list[dict]:
    """Current staff whose leave the viewer may see: their own team, or the chosen team. Needs rls_context."""
    return fetch_all(
        """
        SELECT e.id AS employee_id, u.name AS employee_name, e.job_title, e.team_id, t.name AS team_name, a.access
        FROM app_leave_access() AS a
        JOIN employees AS e ON e.id = a.employee_id
        JOIN users AS u ON u.id = e.user_id
        LEFT JOIN teams AS t ON t.id = e.team_id
        WHERE u.is_active
          AND e.joined_on <= %s
          AND (e.left_on IS NULL OR e.left_on >= %s)
          AND CASE WHEN %s::uuid IS NULL THEN a.in_my_team ELSE e.team_id = %s END
        ORDER BY lower(u.name), e.id
        """,
        (today, today, team_id, team_id),
    )


def list_calendar_people(*, today: date, team_id: UUID | None = None) -> list[dict]:
    """Current staff whose leave can appear in the viewer's calendar, themselves included. Needs rls_context."""
    return fetch_all(
        """
        SELECT e.id AS employee_id, u.name AS employee_name, e.job_title, e.team_id, t.name AS team_name, a.access
        FROM app_leave_access() AS a
        JOIN employees AS e ON e.id = a.employee_id
        JOIN users AS u ON u.id = e.user_id
        LEFT JOIN teams AS t ON t.id = e.team_id
        WHERE u.is_active
          AND e.joined_on <= %s
          AND (e.left_on IS NULL OR e.left_on >= %s)
          AND (%s::uuid IS NULL OR e.team_id = %s)
        ORDER BY lower(u.name), e.id
        """,
        (today, today, team_id, team_id),
    )


def list_birthdays(*, from_day: date, to_day: date, team_id: UUID | None = None) -> list[dict]:
    """Credited birthday and anniversary days of the viewer and the people whose leave they manage. Needs rls_context."""
    return fetch_all(
        """
        SELECT b.employee_id, b.employee_name, b.day, b.leave_type
        FROM app_birthdays(%s, %s) AS b JOIN employees AS e ON e.id = b.employee_id
        WHERE %s::uuid IS NULL OR e.team_id = %s
        ORDER BY b.day, b.employee_name, b.employee_id, b.leave_type
        """,
        (from_day, to_day, team_id, team_id),
    )

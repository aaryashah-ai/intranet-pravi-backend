"""Working-day preview and privacy-safe leave calendar services."""

from __future__ import annotations

from datetime import date
from uuid import UUID

from ninja.errors import HttpError

from apps.common.authentication import AuthenticatedUser
from apps.common.authorization import has_permission
from apps.common.db.queries import fetch_all
from apps.hrms.queries import employees as employee_queries
from apps.hrms.queries import holidays as holiday_queries
from apps.hrms.services.leave_rules import LEAVE_MANAGE_PERMISSION, calculate_working_days

MAX_CALENDAR_SPAN_DAYS = 366


def preview_working_days(*, from_day: date, to_day: date) -> dict:
    """Compute authoritative IST working-day breakdown for a date range."""
    if to_day < from_day:
        raise HttpError(400, "End date cannot be earlier than start date")
    if (to_day - from_day).days > MAX_CALENDAR_SPAN_DAYS:
        raise HttpError(400, "Date range cannot exceed 366 days")

    holidays = holiday_queries.list_holidays(from_day=from_day, to_day=to_day)
    holiday_map = {row["day"]: row["name"] for row in holidays}
    breakdown = calculate_working_days(from_day, to_day, holiday_map)

    return {
        "from_day": breakdown.from_day,
        "to_day": breakdown.to_day,
        "calendar_days": breakdown.calendar_days,
        "working_days": breakdown.working_days,
        "weekend_days": breakdown.weekend_days,
        "holiday_days": breakdown.holiday_days,
        "working_dates": list(breakdown.working_dates),
        "excluded_days": [
            {"day": ex.day, "reason": ex.reason, "name": ex.name}
            for ex in breakdown.excluded_days
        ],
    }


def get_calendar_feed(
    actor: AuthenticatedUser,
    *,
    from_day: date,
    to_day: date,
    team_id: UUID | None = None,
) -> dict:
    """Return holidays and role-scoped leave blocks without personal fields or private reasons."""
    if to_day < from_day:
        raise HttpError(400, "End date cannot be earlier than start date")
    if (to_day - from_day).days > MAX_CALENDAR_SPAN_DAYS:
        raise HttpError(400, "Calendar range cannot exceed 366 days")

    holidays = holiday_queries.list_holidays(from_day=from_day, to_day=to_day)
    is_hr_admin = has_permission(actor, LEAVE_MANAGE_PERMISSION)
    actor_emp = employee_queries.get_employee_by_user_id(actor.id)

    if not is_hr_admin and actor_emp is None:
        return {"from_day": from_day, "to_day": to_day, "holidays": holidays, "leaves": []}

    clauses = [
        "lr.status IN ('approved', 'pending')",
        "lr.from_day <= %s",
        "lr.to_day >= %s",
    ]
    params: list[object] = [to_day, from_day]

    if is_hr_admin:
        if team_id is not None:
            clauses.append("e.team_id = %s")
            params.append(team_id)
    else:
        actor_emp_id = actor_emp["id"]
        if team_id is not None:
            clauses.append("e.team_id = %s")
            params.append(team_id)
        # Non-HR users see only their own requests plus direct reports / managed team members.
        clauses.append(
            "(lr.employee_id = %s OR e.manager_id = %s OR t.manager_id = %s)"
        )
        params.extend((actor_emp_id, actor_emp_id, actor_emp_id))

    leaves = fetch_all(
        f"""
        SELECT
            lr.id,
            lr.employee_id,
            u.name AS employee_name,
            e.job_title,
            e.team_id,
            lr.from_day,
            lr.to_day,
            lr.days,
            lr.status
        FROM leave_requests AS lr
        JOIN employees AS e ON e.id = lr.employee_id
        JOIN users AS u ON u.id = e.user_id
        LEFT JOIN teams AS t ON t.id = e.team_id
        WHERE {' AND '.join(clauses)}
        ORDER BY lr.from_day ASC, u.name ASC
        """,
        params,
    )

    return {
        "from_day": from_day,
        "to_day": to_day,
        "holidays": holidays,
        "leaves": leaves,
    }

"""Working-day preview and privacy-safe leave calendar services."""

from __future__ import annotations

from datetime import date, timedelta
from uuid import UUID

from ninja.errors import HttpError

from apps.common.authentication import AuthenticatedUser
from apps.common.db.rls import rls_context
from apps.hrms.queries import calendar as calendar_queries
from apps.hrms.queries import employees as employee_queries
from apps.hrms.queries import holidays as holiday_queries
from apps.hrms.services.leave_rules import BIRTHDAY_LEAVE, calculate_working_days, first_day_back, today_ist
from apps.hrms.services.requests import days_off

MAX_CALENDAR_SPAN_DAYS = 366


def preview_working_days(actor: AuthenticatedUser, *, from_day: date, to_day: date) -> dict:
    """Compute authoritative IST working-day breakdown for a date range."""
    if to_day < from_day:
        raise HttpError(400, "End date cannot be earlier than start date")
    if (to_day - from_day).days > MAX_CALENDAR_SPAN_DAYS:
        raise HttpError(400, "Date range cannot exceed 366 days")

    employee = employee_queries.get_employee_by_user_id(actor.id)
    breakdown = calculate_working_days(
        from_day, to_day, days_off(employee["id"] if employee else None, from_day, to_day))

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
    """Return holidays and the leave this person may see under the team rules, never reasons."""
    if to_day < from_day:
        raise HttpError(400, "End date cannot be earlier than start date")
    if (to_day - from_day).days > MAX_CALENDAR_SPAN_DAYS:
        raise HttpError(400, "Calendar range cannot exceed 366 days")

    with rls_context(actor.id):
        leaves = calendar_queries.list_visible_leave(from_day=from_day, to_day=to_day, team_id=team_id)
        birthdays = calendar_queries.list_birthdays(from_day=from_day, to_day=to_day)
    today = today_ist()
    for leave in leaves:
        if leave["from_day"] is None:
            # The viewer may only know that this person is away today. Calendars need a day to draw.
            leave["from_day"] = leave["to_day"] = today
    return {
        "from_day": from_day,
        "to_day": to_day,
        "holidays": holiday_queries.list_holidays(from_day=from_day, to_day=to_day),
        "birthdays": birthdays,
        "leaves": leaves,
    }


def get_team_today(actor: AuthenticatedUser, *, team_id: UUID | None = None) -> dict:
    """Who in the viewer's team is away today. People whose leave they may not see are left out."""
    today = today_ist()
    until = today + timedelta(days=MAX_CALENDAR_SPAN_DAYS)
    with rls_context(actor.id):
        people = calendar_queries.list_visible_people(today=today, team_id=team_id)
        leaves = calendar_queries.list_visible_leave(from_day=today, to_day=until, team_id=team_id)
        birthdays = calendar_queries.list_birthdays(from_day=today, to_day=until)
    holidays = {row["day"] for row in holiday_queries.list_holidays(from_day=today, to_day=until)}

    approved: dict[UUID, list[dict]] = {}
    for leave in leaves:
        if leave["status"] == "approved":
            approved.setdefault(leave["employee_id"], []).append(leave)

    for birthday in birthdays:
        approved.setdefault(birthday["employee_id"], []).insert(
            0, {"leave_type": BIRTHDAY_LEAVE, "from_day": birthday["day"], "to_day": birthday["day"]})

    for person in people:
        own = approved.get(person["employee_id"], [])
        # A missing start day means the viewer may only know that the person is away today.
        current = next((row for row in own if row["from_day"] is None or row["from_day"] <= today), None)
        person["away"] = current is not None
        person["leave_type"] = current["leave_type"] if current else None
        person["returns_on"] = (
            first_day_back(today, [(row["from_day"], row["to_day"]) for row in own], holidays)
            if current and all(row["from_day"] for row in own) else None
        )
    return {"day": today, "people": people}

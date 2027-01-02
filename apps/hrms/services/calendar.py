"""Working-day preview and privacy-safe leave calendar services."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID

from ninja.errors import HttpError

from apps.common.authentication import AuthenticatedUser
from apps.common.db.rls import rls_context
from apps.hrms.queries import calendar as calendar_queries
from apps.hrms.queries import employees as employee_queries
from apps.hrms.queries import holidays as holiday_queries
from apps.hrms.services.leave_rules import FULL_DAY, calculate_working_days, first_day_back, needs_no_approval, part_of_day, today_ist, unpaid_part
from apps.hrms.services.approver import resolve_approver
from apps.hrms.services.leave_types import requestable
from apps.hrms.services.special_days import dates_between
from apps.people.queries.team_settings import get_saturdays_off
from apps.hrms.services.requests import attach_details, days_left, days_off

MAX_CALENDAR_SPAN_DAYS = 366


def describe_approver(actor: AuthenticatedUser) -> dict:
    """Who will decide this person's next request. Nobody has to when employee_id is None."""
    employee = employee_queries.get_employee_by_user_id(actor.id)
    if employee is None:
        raise HttpError(403, "Employee profile required")
    if needs_no_approval(actor.role):
        return {"employee_id": None, "name": None, "with_hr": False}
    approver_id, moved_at = resolve_approver(employee, today=today_ist())
    return {"employee_id": approver_id, "name": employee_queries.get_employee_summary_by_id(approver_id)["name"],
            "with_hr": moved_at is not None}


def preview_working_days(
    actor: AuthenticatedUser, *, from_day: date, to_day: date, day_part: str = FULL_DAY, starts_midday: bool = False,
    ends_midday: bool = False, leave_type_id: UUID | None = None,
) -> dict:
    """Compute authoritative IST working-day breakdown for a date range, and how much of it would be unpaid."""
    if to_day < from_day:
        raise HttpError(400, "End date cannot be earlier than start date")
    if (to_day - from_day).days > MAX_CALENDAR_SPAN_DAYS:
        raise HttpError(400, "Date range cannot exceed 366 days")
    if day_part != FULL_DAY and from_day != to_day:
        raise HttpError(400, "Half-day leave is for one day")
    if (starts_midday or ends_midday) and from_day == to_day:
        raise HttpError(400, "Leave that starts or ends at midday needs more than one day")

    employee = employee_queries.get_employee_by_user_id(actor.id)
    breakdown = calculate_working_days(
        from_day, to_day, days_off(employee["id"] if employee else None, from_day, to_day), day_part, starts_midday, ends_midday,
        get_saturdays_off())

    leave_type = requestable(leave_type_id)
    # Without a balance there is nothing unpaid. The most days each time is checked when the request is sent.
    unpaid = Decimal(0) if employee is None or (leave_type and leave_type["per_occasion"]) else unpaid_part(
        breakdown.working_days, days_left(employee["id"], leave_type_id))

    return {
        "unpaid_days": unpaid,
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

    today = today_ist()
    with rls_context(actor.id):
        leaves = calendar_queries.list_visible_leave(from_day=from_day, to_day=to_day, team_id=team_id)
        birthdays = calendar_queries.list_birthdays(from_day=from_day, to_day=to_day, team_id=team_id)
        people = calendar_queries.list_calendar_people(today=today, team_id=team_id)
        leaves = attach_details(actor, leaves)
    birthdays = _mark_birthdays(people, birthdays, from_day, to_day)
    for leave in leaves:
        if leave["from_day"] is None:
            # The viewer may only know that this person is away today. Calendars need a day to draw.
            leave["from_day"] = leave["to_day"] = today
    return {
        "from_day": from_day,
        "to_day": to_day,
        "saturdays_off": get_saturdays_off(),
        "holidays": holiday_queries.list_holidays(from_day=from_day, to_day=to_day),
        "people": people,
        "birthdays": birthdays,
        "leaves": leaves,
    }


def _mark_birthdays(people: list[dict], taken: list[dict], from_day: date, to_day: date) -> list[dict]:
    """Everyone's birthday and anniversary, with on_leave where the person takes that day off and the viewer may know it."""
    names = {person["employee_id"]: person["employee_name"] for person in people}
    off = {(row["employee_id"], row["day"], row["leave_type"]) for row in taken}
    rows = [{**row, "on_leave": (row["employee_id"], row["day"], row["leave_type"]) in off}
            for row in dates_between(names, from_day, to_day)]
    shown = {(row["employee_id"], row["day"], row["leave_type"]) for row in rows}
    # A day that was taken stays, also when the date on the profile has changed since.
    rows += [{**row, "on_leave": True} for row in taken if (row["employee_id"], row["day"], row["leave_type"]) not in shown]
    return sorted(rows, key=lambda row: (row["day"], row["employee_name"], row["leave_type"]))


def get_team_today(actor: AuthenticatedUser, *, team_id: UUID | None = None) -> dict:
    """Who in the viewer's team is away today. People whose leave they may not see are left out."""
    today = today_ist()
    until = today + timedelta(days=MAX_CALENDAR_SPAN_DAYS)
    with rls_context(actor.id):
        people = calendar_queries.list_visible_people(today=today, team_id=team_id)
        leaves = calendar_queries.list_visible_leave(from_day=today, to_day=until, team_id=team_id)
        birthdays = calendar_queries.list_birthdays(from_day=today, to_day=until)
    holidays = {row["day"] for row in holiday_queries.list_holidays(from_day=today, to_day=until)}
    saturdays_off = get_saturdays_off()

    approved: dict[UUID, list[dict]] = {}
    for leave in leaves:
        if leave["status"] == "approved" and not leave["working"]:  # Working from home is not being away.
            approved.setdefault(leave["employee_id"], []).append(leave)

    for birthday in birthdays:
        approved.setdefault(birthday["employee_id"], []).insert(
            0, {"leave_type": birthday["leave_type"], "from_day": birthday["day"], "to_day": birthday["day"], "day_part": FULL_DAY})

    for person in people:
        own = approved.get(person["employee_id"], [])
        # A missing start day means the viewer may only know that the person is away today.
        current = next((row for row in own if row["from_day"] is None or row["from_day"] <= today), None)
        person["away"] = current is not None
        person["leave_type"] = current["leave_type"] if current else None
        person["day_part"] = part_of_day(current, today) if current else None
        person["returns_on"] = None
        if current and all(row["from_day"] for row in own):
            halves = [day for row in own for day in {row["from_day"], row["to_day"]} if part_of_day(row, day) != FULL_DAY]
            # Both halves of one day are a whole day off, also when they belong to different leave.
            half = {day for day in halves if halves.count(day) < 2}
            whole = [(row["from_day"] + timedelta(days=row["from_day"] in half), row["to_day"] - timedelta(days=row["to_day"] in half))
                     for row in own]
            if halves.count(today) == 2:
                person["day_part"] = FULL_DAY
            person["returns_on"] = today if person["day_part"] == "first_half" else first_day_back(today, whole, holidays, saturdays_off)
    return {"day": today, "people": people}

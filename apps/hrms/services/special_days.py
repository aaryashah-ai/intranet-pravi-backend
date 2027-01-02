"""Birthday and wedding anniversary leave.

One day off a year, for either the birthday or the wedding anniversary, on the date itself. The person takes it by choosing
that date, without anyone's approval, and it is never carried over or moved to another day. It does not use the leave
balance. On a weekend or holiday there is no day off. The leave policy can also give them on a day of the month instead.
Then they are ordinary leave types with a balance, see leave_types.py.
"""

from __future__ import annotations

from datetime import date, timedelta
from uuid import UUID

from ninja.errors import HttpError

from apps.common.authentication import AuthenticatedUser
from apps.common.authorization import require_permission
from apps.common.services.audit import audited_transaction, record_event
from apps.hrms.queries import employees as employee_queries
from apps.hrms.queries import leave_types as type_queries
from apps.hrms.queries import requests as request_queries
from apps.hrms.services import notifications
from apps.hrms.services.approver import resolve_approver
from apps.hrms.services.leave_rules import (
    ANNIVERSARY_LEAVE,
    BIRTHDAY_LEAVE,
    LEAVE_MANAGE_PERMISSION,
    SPECIAL_LEAVE_NAMES,
    calculate_working_days,
    date_in_year,
    earliest_leave_start,
    given_on_date,
    is_covered,
    today_ist,
)
from apps.hrms.services.requests import days_off
from apps.people.queries import employees as people_queries
from apps.people.queries.team_settings import get_saturdays_off

# How far ahead the dashboard looks.
CELEBRATION_DAYS = 30

# Why there is no day to credit, for someone who tries to do it by hand.
REFUSALS = {
    "not_given": (409, "The leave policy does not give {name} leave on the date itself in that year"),
    "no_date": (422, "This employee has no {date_name} on record"),
    "too_early": (422, "The first wedding anniversary is one year after the wedding"),
    "on_birthday": (409, "The wedding anniversary is on their birthday, so it is one day off"),
    "not_employed": (422, "This employee does not work here on that day"),
    "credited": (409, "Birthday or anniversary leave is already used for this year"),
    "day_off": (422, "The {name} is on a weekend or holiday, so there is no day off this year"),
    "has_leave": (409, "This employee already has leave on their {name}. Cancel that leave first"),
    "not_covered": (422, "The leave policy does not cover this employee"),
}


def _given_on_date(year: int) -> list[str]:
    """Which of the two are a day off on the date itself. Birthdays first: when both are on one date, that is the day."""
    given = {row["special"] for row in type_queries.list_special() if given_on_date(row, year)}
    return [leave_type for leave_type in (BIRTHDAY_LEAVE, ANNIVERSARY_LEAVE) if leave_type in given]


def _find_day(record: dict, leave_type: str, year: int, given: list[str]) -> tuple[date | None, str | None]:
    """The day in this year, or why there is none. The dates themselves are private."""
    if leave_type not in given:
        return None, "not_given"
    birthday = date_in_year(year, record["date_of_birth"]) if record["date_of_birth"] else None
    if leave_type == BIRTHDAY_LEAVE:
        return birthday, None if birthday else "no_date"
    wedding_date = record["wedding_date"]
    if wedding_date is None:
        return None, "no_date"
    if year <= wedding_date.year:
        return None, "too_early"
    day = date_in_year(year, wedding_date)
    return day, "on_birthday" if day == birthday and BIRTHDAY_LEAVE in given else None


def _is_day_off(day: date) -> bool:
    return calculate_working_days(day, day, days_off(None, day, day), saturdays_off=get_saturdays_off()).working_days == 0


def _taken(employee_id: UUID, year: int) -> dict | None:
    """The birthday or anniversary day of this year, whichever of the two it was for."""
    found = request_queries.list_special_days(employee_id, date(year, 1, 1), date(year, 12, 31))
    return found[0] if found else None


def _check(employee: dict, record: dict, leave_type: str, year: int, given: list[str]) -> tuple[date | None, str | None]:
    """The day to credit, or why it cannot be. The employee row is locked."""
    if not is_covered(employee_queries.get_leave_group(employee["id"])):
        return None, "not_covered"
    day, problem = _find_day(record, leave_type, year, given)
    if problem:
        return day, problem
    if not employee["is_active"] or day < employee["joined_on"] or (employee["left_on"] and day > employee["left_on"]):
        return day, "not_employed"
    if _taken(employee["id"], year):
        return day, "credited"
    if _is_day_off(day):
        return day, "day_off"
    if request_queries.has_leave_on(employee["id"], day):
        return day, "has_leave"
    return day, None


def _credit(actor: AuthenticatedUser, employee: dict, *, leave_type: str, day: date, approver_id: UUID) -> dict:
    created = request_queries.insert_special_leave(
        employee_id=employee["id"], leave_type=leave_type, reason=f"{SPECIAL_LEAVE_NAMES[leave_type].capitalize()} leave",
        day=day, approver_id=approver_id, credited_by=actor.id)
    record_event(
        actor_id=actor.id,
        action=f"leave_request.{leave_type}_credited",
        entity="leave_requests",
        entity_id=created["id"],
        old_value={},
        new_value={"employee_id": str(employee["id"]), "year": day.year, "status": "approved"},
    )
    notifications.notify_special_day_credited(actor_user_id=actor.id, request_id=created["id"])
    return created


@audited_transaction
def credit_special_day(
    actor: AuthenticatedUser, *, employee_id: UUID, leave_type: str = BIRTHDAY_LEAVE, year: int | None = None,
) -> dict:
    """Give someone their day, for one who cannot take it themselves."""
    require_permission(actor, LEAVE_MANAGE_PERMISSION)
    name = SPECIAL_LEAVE_NAMES[leave_type]
    today = today_ist()
    year = year or today.year
    if year not in (today.year, today.year + 1):
        raise HttpError(400, f"Credit {name} leave for this year or the next")
    own = employee_queries.get_employee_by_user_id(actor.id)
    if own is not None and own["id"] == employee_id:
        raise HttpError(403, f"Someone else with leave management access must credit your {name} leave")
    employee = employee_queries.get_employee_for_update(employee_id)
    if employee is None:
        raise HttpError(404, "Employee not found")
    day, problem = _check(employee, people_queries.get_record(employee_id), leave_type, year, _given_on_date(year))
    if problem:
        status, message = REFUSALS[problem]
        date_name = "date of birth" if leave_type == BIRTHDAY_LEAVE else "wedding date"
        text = message.format(name=name, date_name=date_name)
        raise HttpError(status, text[0].upper() + text[1:])
    # Every request names an approver. Someone without an employee record uses the employee's usual one.
    approver_id = own["id"] if own is not None else resolve_approver(employee, today=today)[0]
    return _credit(actor, employee, leave_type=leave_type, day=day, approver_id=approver_id)


def find_own_day(actor: AuthenticatedUser, day: date) -> dict:
    """What choosing this day for leave means for the person asking, when it is their birthday or anniversary.

    status is none for any other day. Otherwise it says whether the day off can be taken, and if not why not: used
    (the one day of the year is gone), day_off (a weekend or holiday), has_leave or closed.
    """
    employee = employee_queries.get_employee_by_user_id(actor.id)
    nothing = {"leave_type": None, "status": "none", "used_on": None}
    if employee is None or not is_covered(employee_queries.get_leave_group(employee["id"])):
        return nothing
    record = people_queries.get_record(employee["id"])
    given = _given_on_date(day.year)
    # Birthdays come first in given, so a date that is both is the birthday.
    leave_type = next((kind for kind in given if _find_day(record, kind, day.year, given) == (day, None)), None)
    if leave_type is None:
        return nothing
    today = today_ist()
    used = _taken(employee["id"], day.year)
    if used:
        status = "used"
    elif _is_day_off(day):
        status = "day_off"
    elif (day < earliest_leave_start(today) or day.year > today.year + 1 or day < employee["joined_on"]
          or (employee["left_on"] and day > employee["left_on"])):
        status = "closed"
    elif request_queries.has_leave_on(employee["id"], day):
        status = "has_leave"
    else:
        status = "available"
    return {"leave_type": leave_type, "status": status, "used_on": used and used["day"]}


# Why someone cannot take the day.
OWN_REFUSALS = {
    "none": (422, "Choose your birthday or wedding anniversary"),
    "used": (409, "Birthday or anniversary leave is already used for this year"),
    "day_off": (422, "That day is already off"),
    "closed": (422, "That day can no longer be taken"),
    "has_leave": (409, "You already have leave on that day. Cancel it first"),
}


@audited_transaction
def take_own_day(actor: AuthenticatedUser, *, day: date) -> dict:
    """Use this year's birthday or anniversary day. It needs no approval, and nobody is sent anything."""
    employee = employee_queries.get_employee_by_user_id(actor.id)
    if employee is None:
        raise HttpError(403, "Employee profile required")
    # Locked, so two requests cannot both take the one day.
    employee_queries.get_employee_for_update(employee["id"])
    found = find_own_day(actor, day)
    if found["status"] != "available":
        raise HttpError(*OWN_REFUSALS[found["status"]])
    leave_type = found["leave_type"]
    created = request_queries.insert_special_leave(
        employee_id=employee["id"], leave_type=leave_type, reason=f"{SPECIAL_LEAVE_NAMES[leave_type].capitalize()} leave",
        day=day, approver_id=None, credited_by=actor.id)
    record_event(actor_id=actor.id, action=f"leave_request.{leave_type}_taken", entity="leave_requests",
                 entity_id=created["id"], old_value={},
                 new_value={"employee_id": str(employee["id"]), "year": day.year, "status": "approved"})
    return created


def describe_special_days(employee_id: UUID) -> dict[str, dict | None]:
    """This year's days, for the employee and leave managers. The year of birth or of the wedding is never shown.

    None when it is not given on the date itself this year.
    """
    record = people_queries.get_record(employee_id)
    year = today_ist().year
    if not is_covered(record["leave_group"]):
        return {"birthday_leave": None, "anniversary_leave": None}
    given = _given_on_date(year)

    taken = _taken(employee_id, year)

    def describe(leave_type: str, no_date: str) -> dict | None:
        day, problem = _find_day(record, leave_type, year, given)
        if taken and taken["leave_type"] == leave_type:
            return {"status": "credited", "day": taken["day"]}
        if problem == "not_given":
            return None
        if taken:  # The one day of the year went to the other of the two.
            return {"status": "other_taken", "day": day}
        if problem:
            return {"status": no_date if problem == "no_date" else problem, "day": day}
        return {"status": "day_off" if _is_day_off(day) else "not_credited", "day": day}

    return {"birthday_leave": describe(BIRTHDAY_LEAVE, "no_date_of_birth"),
            "anniversary_leave": describe(ANNIVERSARY_LEAVE, "no_wedding_date")}


def dates_between(names: dict, first: date, last: date) -> list[dict]:
    """The birthdays and wedding anniversaries of these people from first to last, also on weekends and holidays.

    names is {employee id: name}. The day is all that comes out: never the year of birth or of the wedding.
    """
    found = []
    for record in people_queries.list_yearly_dates(list(names)):
        for leave_type, date_of in ((BIRTHDAY_LEAVE, record["date_of_birth"]), (ANNIVERSARY_LEAVE, record["wedding_date"])):
            for year in range(first.year, last.year + 1):
                if date_of is not None and year > date_of.year and first <= (day := date_in_year(year, date_of)) <= last:
                    found.append({"employee_id": record["id"], "employee_name": names[record["id"]],
                                  "leave_type": leave_type, "day": day})
    return sorted(found, key=lambda row: (row["day"], row["employee_name"], row["leave_type"]))


def list_celebrations(*, today: date | None = None) -> list[dict]:
    """Everyone's birthdays and wedding anniversaries of the next weeks. Every signed-in person sees them."""
    today = today or today_ist()
    names = {row["employee_id"]: row["employee_name"] for row in employee_queries.list_current_employees(today)}
    return dates_between(names, today, today + timedelta(days=CELEBRATION_DAYS))

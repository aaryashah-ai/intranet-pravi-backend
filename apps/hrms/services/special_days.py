"""Birthday and wedding anniversary leave.

One day off on the date itself, once a year. It needs no approval and never uses the leave balance. On a weekend or
holiday there is no day off that year, and it is never moved to another day. The leave policy can also give them on a day
of the month instead. Then they are ordinary leave types with a balance, see leave_types.py.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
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
    given_on_date,
    today_ist,
)
from apps.hrms.services.requests import days_off
from apps.people.queries import employees as people_queries

logger = logging.getLogger(__name__)

# How far ahead the dashboard looks.
CELEBRATION_DAYS = 30

# Why there is no day to credit, for someone who tries to do it by hand.
REFUSALS = {
    "not_given": (409, "The leave policy does not give {name} leave on the date itself in that year"),
    "no_date": (422, "This employee has no {date_name} on record"),
    "too_early": (422, "The first wedding anniversary is one year after the wedding"),
    "on_birthday": (409, "The wedding anniversary is on their birthday, so it is one day off"),
    "not_employed": (422, "This employee does not work here on that day"),
    "credited": (409, "{name} leave is already credited for this year"),
    "day_off": (422, "The {name} is on a weekend or holiday, so there is no day off this year"),
    "has_leave": (409, "This employee already has leave on their {name}. Cancel that leave first"),
}


@dataclass(frozen=True, slots=True)
class CreditResult:
    credited: int
    skipped_for_leave: int
    failed: int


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
    return calculate_working_days(day, day, days_off(None, day, day)).working_days == 0


def _check(employee: dict, record: dict, leave_type: str, year: int, given: list[str]) -> tuple[date | None, str | None]:
    """The day to credit, or why it cannot be. The employee row is locked."""
    day, problem = _find_day(record, leave_type, year, given)
    if problem:
        return day, problem
    if not employee["is_active"] or day < employee["joined_on"] or (employee["left_on"] and day > employee["left_on"]):
        return day, "not_employed"
    if request_queries.list_special_days(employee["id"], date(year, 1, 1), date(year, 12, 31), leave_type=leave_type):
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
    """Credit one day by hand, for what the daily job leaves to HR."""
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


@audited_transaction
def _credit_person(actor: AuthenticatedUser, employee_id: UUID, today: date, given: list[str]) -> tuple[int, int]:
    employee = employee_queries.get_employee_for_update(employee_id)
    record = people_queries.get_record(employee_id)
    credited = skipped = 0
    for leave_type in given:
        # Also a day that HR took back. Crediting it again is for HR to decide.
        if request_queries.list_special_days(
                employee_id, date(today.year, 1, 1), date(today.year, 12, 31), leave_type=leave_type, taken_back=True):
            continue
        day, problem = _check(employee, record, leave_type, today.year, given)
        if day is None or day < today:
            continue  # A date added after it had passed is left to HR.
        if problem == "has_leave":
            skipped += 1
            notifications.notify_special_day_skipped(
                actor_user_id=actor.id, employee_id=employee_id, leave_type=leave_type, year=today.year)
        elif problem is None:
            _credit(actor, employee, leave_type=leave_type, day=day, approver_id=resolve_approver(employee, today=today)[0])
            credited += 1
    return credited, skipped


def credit_upcoming_days(actor: AuthenticatedUser, *, today: date | None = None) -> CreditResult:
    """Credit everyone's days still to come this year. Safe to repeat: each day is given once.

    Each person has their own transaction, so a problem with one does not hold back the others.
    """
    today = today or today_ist()
    credited = skipped = failed = 0
    given = _given_on_date(today.year)
    for person in employee_queries.list_current_employees(today, joining_later=True):
        try:
            new, left_out = _credit_person(actor, person["employee_id"], today, given)
        except Exception:
            logger.exception("Birthday and anniversary leave failed for employee %s", person["employee_id"])
            failed += 1
            continue
        credited += new
        skipped += left_out
    return CreditResult(credited=credited, skipped_for_leave=skipped, failed=failed)


def describe_special_days(employee_id: UUID) -> dict[str, dict | None]:
    """This year's days, for the employee and leave managers. The year of birth or of the wedding is never shown.

    None when it is not given on the date itself this year.
    """
    record = people_queries.get_record(employee_id)
    year = today_ist().year
    given = _given_on_date(year)

    def describe(leave_type: str, no_date: str) -> dict | None:
        credited = request_queries.list_special_days(
            employee_id, date(year, 1, 1), date(year, 12, 31), leave_type=leave_type)
        if credited:
            return {"status": "credited", "day": credited[0]["day"]}
        day, problem = _find_day(record, leave_type, year, given)
        if problem == "not_given":
            return None
        if problem:
            return {"status": no_date if problem == "no_date" else problem, "day": day}
        return {"status": "day_off" if _is_day_off(day) else "not_credited", "day": day}

    return {"birthday_leave": describe(BIRTHDAY_LEAVE, "no_date_of_birth"),
            "anniversary_leave": describe(ANNIVERSARY_LEAVE, "no_wedding_date")}


def list_celebrations(*, today: date | None = None) -> list[dict]:
    """Everyone's birthdays and wedding anniversaries of the next weeks, also on weekends and holidays.

    Every signed-in person sees them, so the day is all they get: never the year of birth or of the wedding.
    """
    today = today or today_ist()
    until = today + timedelta(days=CELEBRATION_DAYS)
    names = {row["employee_id"]: row["employee_name"] for row in employee_queries.list_current_employees(today)}
    found = []
    for record in people_queries.list_yearly_dates(list(names)):
        for leave_type, first in ((BIRTHDAY_LEAVE, record["date_of_birth"]), (ANNIVERSARY_LEAVE, record["wedding_date"])):
            for year in {today.year, until.year}:
                if first is not None and year > first.year and today <= (day := date_in_year(year, first)) <= until:
                    found.append({"employee_id": record["id"], "employee_name": names[record["id"]],
                                  "leave_type": leave_type, "day": day})
    return sorted(found, key=lambda row: (row["day"], row["employee_name"], row["leave_type"]))

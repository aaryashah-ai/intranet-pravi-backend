"""Idempotent leave credit and year-end carry-forward/expiry services."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID

from ninja.errors import HttpError

from apps.common.authentication import AuthenticatedUser
from apps.common.authorization import require_permission
from apps.common.services.audit import audited_transaction, record_event
from apps.hrms.queries import employees as employee_queries
from apps.hrms.queries import leave_types as type_queries
from apps.hrms.queries import ledger as ledger_queries
from apps.hrms.queries import requests as request_queries
from apps.hrms.services.leave_rules import (
    BIRTHDAY_LEAVE,
    LEAVE_MANAGE_PERMISSION,
    NOT_COVERED,
    calculate_year_end_expiry,
    credit_day_of,
    credit_rule,
    is_covered,
    is_scheduled,
    overlapping_periods,
    part_of_period,
    period_bounds,
    period_for_date,
    quantize_days,
    today_ist,
    year_end_cutoff_utc,
)
from apps.people.queries.employees import list_yearly_dates
from apps.people.queries.team_settings import get_company

# A missed credit can still be credited within a year. Ledger rows cannot be deleted if one is wrong.
MAX_CREDIT_DELAY = timedelta(days=366)
# Leave policy 1.1. What was given before it stays as it was.
POLICY_2027 = date(2027, 1, 1)


@dataclass(frozen=True, slots=True)
class AccrualBatchResult:
    period: str
    processed_employees: int
    created_entries: int
    skipped_entries: int


def _policy(leave_type_id: UUID | None) -> dict:
    """The days and schedule of ordinary leave, or of one leave type. Both have the same fields."""
    policy = get_company() if leave_type_id is None else type_queries.get_type(leave_type_id)
    if policy is None or not policy["leave_is_active" if leave_type_id is None else "is_active"] or policy.get("per_occasion"):
        raise HttpError(404, "Leave type not found")
    return policy


def _with_date(employees: list[dict], special: str, year: int) -> list[dict]:
    """The people whose birthday or anniversary is on record. The first anniversary is a year after the wedding."""
    field = "date_of_birth" if special == BIRTHDAY_LEAVE else "wedding_date"
    dates = {row["id"]: row[field] for row in list_yearly_dates([emp["id"] for emp in employees])}
    return [emp for emp in employees if dates[emp["id"]] and dates[emp["id"]].year < year]


@audited_transaction
def run_leave_credit(
    actor: AuthenticatedUser,
    *,
    period: str,
    leave_type_id: UUID | None = None,
    early: bool = False,
    require_authz: bool = True,
    today: date | None = None,
    joiners_only: bool = False,
) -> AccrualBatchResult:
    """Credit each eligible employee their days for one period idempotently: 2027-04, 2027-Q2, 2027-H1 or 2027.

    Someone who joins during the period gets ordinary leave for the part of it they work. joiners_only leaves out
    everyone who was already there when it began.

    early gives the days of a new leave type before the day of the month on which they are usually given.
    """
    if require_authz:
        require_permission(actor, LEAVE_MANAGE_PERMISSION)

    try:
        period_start, period_end = period_bounds(period)
    except ValueError as exc:
        raise HttpError(400, str(exc)) from exc
    today = today or today_ist()
    if period_start > today:
        raise HttpError(400, "This period has not started yet")
    if period_start < today - MAX_CREDIT_DELAY:
        raise HttpError(400, "This period is too old to credit. Use a correction instead")
    policy = _policy(leave_type_id)
    rule = credit_rule(policy, period_start)
    expected = period_for_date(rule.every, period_start)
    if period != expected:
        raise HttpError(400, f"This does not match how often leave is given. Use {expected}")
    credit_day = credit_day_of(period, policy["leave_credit_day"])
    if credit_day > today and not early:
        raise HttpError(400, f"The days for this period are given on {credit_day.day} {credit_day:%B %Y}")

    # The ledger forbids zero-day rows, so people whose team earns nothing are left out. A team's own number is for
    # ordinary leave only.
    eligible = [
        {**emp, "days": days} for emp in employee_queries.list_eligible_employees_for_period(
            period_start, min(period_end, today))  # Nobody gets leave before their first day.
        if is_covered(emp["leave_group"]) and (days := rule.days if leave_type_id is not None or emp["team_leave_days"] is None else emp["team_leave_days"]) > 0
    ]
    if policy.get("special") is not None:
        eligible = _with_date(eligible, policy["special"], period_start.year)
    if leave_type_id is None:
        if joiners_only:
            eligible = [emp for emp in eligible if emp["joined_on"] >= period_start]
        eligible = [{**emp, "days": days} for emp in eligible if (days := emp["days"] if emp["joined_on"] <= period_start
                    else part_of_period(Decimal(emp["days"]), emp["joined_on"], period_end, period_start, period_end)) > 0]
    overlapping = overlapping_periods(period)
    created = 0
    skipped = 0

    for emp in eligible:
        locked = employee_queries.get_employee_for_update(emp["id"])
        if locked is None:
            continue
        credit_days = quantize_days(emp["days"])
        inserted = ledger_queries.insert_credit_if_absent(
            employee_id=emp["id"],
            days=credit_days,
            period=period,
            overlapping=overlapping,
            note=f"Leave credit ({period})",
            created_by=actor.id,
            leave_type_id=leave_type_id,
        )
        if inserted is None:
            skipped += 1
            continue
        created += 1
        request_queries.recount_unpaid(emp["id"])
        record_event(
            actor_id=actor.id,
            action="leave_entry.credited",
            entity="leave_entries",
            entity_id=inserted["id"],
            old_value={},
            new_value={
                "employee_id": str(emp["id"]),
                "period": period,
                "days": str(credit_days),
                **({"leave_type_id": str(leave_type_id)} if leave_type_id is not None else {}),
            },
        )

    return AccrualBatchResult(
        period=period,
        processed_employees=len(eligible),
        created_entries=created,
        skipped_entries=skipped,
    )


def _policies() -> list[tuple[UUID | None, dict]]:
    company = get_company()
    return [*([(None, company)] if company["leave_is_active"] else []),
            *((row["id"], row) for row in type_queries.list_types() if not row["per_occasion"])]


def credit_due(actor: AuthenticatedUser, *, today: date | None = None) -> list[AccrualBatchResult]:
    """Everything that is given today, for the daily job. Safe to repeat.

    It also makes up for a day that was missed, or that the policy moved to an earlier one, until the end of that month.
    Somebody who joined after the others got their days still waits for the next period.
    """
    today = today or today_ist()
    results = []
    for type_id, policy in _policies():
        period = period_for_date(credit_rule(policy, today).every, today)
        first, credit_day = period_bounds(period)[0], credit_day_of(period, policy["leave_credit_day"])
        if credit_day > today or today.month != first.month or not is_scheduled(policy, first):
            continue
        if credit_day < today and ledger_queries.is_period_credited(period, leave_type_id=type_id):
            continue
        results.append(run_leave_credit(actor, period=period, leave_type_id=type_id, require_authz=False, today=today))
    joined = _credit_joiners(actor, today)
    if joined is not None and joined.created_entries:
        results.append(joined)
    settle_credits(actor, today=today)
    return results


def _credit_joiners(actor: AuthenticatedUser, today: date) -> AccrualBatchResult | None:
    """Ordinary leave for people who joined after the days of this period were given."""
    company = get_company()
    if not company["leave_is_active"]:
        return None
    period = period_for_date(credit_rule(company, today).every, today)
    if credit_day_of(period, company["leave_credit_day"]) > today:
        return None
    return run_leave_credit(actor, period=period, require_authz=False, today=today, joiners_only=True)


@audited_transaction
def settle_credits(actor: AuthenticatedUser, *, today: date | None = None) -> int:
    """Work out again the ordinary leave that was given, where it no longer fits. Safe to repeat.

    Someone with a last working day keeps the part of that period they work (policy 5.1.5), also when the day is moved or
    removed. Someone the policy no longer covers gives back what this period gave, and gets it again if that is undone.
    Days taken beyond what is left put the balance below zero, which is what is recovered from a final settlement.
    Returns how many entries were made.
    """
    today = today or today_ist()
    made = 0
    for row in ledger_queries.list_credits_to_settle(sorted(NOT_COVERED)):
        start, end = period_bounds(row["period"])
        if start < POLICY_2027 or end < today - MAX_CREDIT_DELAY:
            continue
        first, left_on = max(start, row["joined_on"]), row["left_on"]
        if left_on is None or left_on >= end:
            due = row["credited"]
        else:
            due = part_of_period(row["credited"], first, left_on, first, end) if left_on >= first else Decimal(0)
        leaving = quantize_days(due - row["credited"] - row["leaving"])
        made += _settle(actor, row, leaving, ledger_queries.LEAVING_NOTE, "leaving_recalculated")
        # Earlier periods stay as they are: the person was covered then.
        if start <= today <= end:
            uncovered = -due if not is_covered(row["leave_group"]) else Decimal(0)
            made += _settle(actor, row, quantize_days(uncovered - row["uncovered"]), ledger_queries.NOT_COVERED_NOTE,
                            "coverage_recalculated")
    return made


def _settle(actor: AuthenticatedUser, row: dict, difference: Decimal, note: str, action: str) -> int:
    if not difference:
        return 0
    employee_queries.get_employee_for_update(row["employee_id"])
    entry = ledger_queries.insert_correction_entry(
        employee_id=row["employee_id"], days=difference, note=note + row["period"], created_by=actor.id)
    request_queries.recount_unpaid(row["employee_id"])
    record_event(actor_id=actor.id, action=f"leave_entry.{action}", entity="leave_entries", entity_id=entry["id"],
                 old_value={}, new_value={"employee_id": str(row["employee_id"]), "period": row["period"],
                                          "days": str(difference)})
    return 1


@audited_transaction
def run_year_end_expiry(
    actor: AuthenticatedUser,
    *,
    year: int,
    require_authz: bool = True,
    today: date | None = None,
) -> AccrualBatchResult:
    """Expire unused balance above each team's carry limit for leave year YYYY idempotently.

    Skips inserting a row when excess is zero because leave_entries forbids zero-day rows.
    """
    if require_authz:
        require_permission(actor, LEAVE_MANAGE_PERMISSION)
    if year < 2000 or year > 2100:
        raise HttpError(400, "Invalid leave year")
    if year >= (today or today_ist()).year:
        raise HttpError(400, "This leave year has not ended yet")

    period = str(year)
    cutoff_utc = year_end_cutoff_utc(year)

    year_start, year_end = period_bounds(period)
    eligible = employee_queries.list_eligible_employees_for_period(year_start, year_end)

    created = 0
    skipped = 0
    # Days left of a removed type end too.
    kinds = [None, *(row for row in type_queries.list_types(removed=True) if not row["per_occasion"])]

    for emp, kind in ((emp, kind) for emp in eligible for kind in kinds):
        locked = employee_queries.get_employee_for_update(emp["id"])
        if locked is None:
            continue
        type_id = kind and kind["id"]
        carry_limit = kind["leave_carry_limit"] if kind else emp["leave_carry_limit"]
        closing_balance = ledger_queries.get_employee_balance(emp["id"], leave_type_id=type_id, before_utc=cutoff_utc)
        expiry_delta = calculate_year_end_expiry(closing_balance, carry_limit)
        if expiry_delta == Decimal("0.00"):
            skipped += 1
            continue

        inserted = ledger_queries.insert_year_end_expiry_if_absent(
            employee_id=emp["id"],
            days=expiry_delta,
            period=period,
            note=f"Year-end expiry above carry limit ({carry_limit} days)",
            created_by=actor.id,
            leave_type_id=type_id,
        )
        if inserted is None:
            skipped += 1
            continue
        created += 1
        request_queries.recount_unpaid(emp["id"])
        record_event(
            actor_id=actor.id,
            action="leave_entry.year_end_expired",
            entity="leave_entries",
            entity_id=inserted["id"],
            old_value={"employee_id": str(emp["id"]), "closing_balance": str(closing_balance)},
            new_value={
                "employee_id": str(emp["id"]),
                "period": period,
                "days": str(expiry_delta),
                "carry_limit": carry_limit,
                **({"leave_type_id": str(type_id)} if type_id is not None else {}),
            },
        )

    return AccrualBatchResult(
        period=period,
        processed_employees=len(eligible),
        created_entries=created,
        skipped_entries=skipped,
    )


@audited_transaction
def run_year_start_rollover(
    actor: AuthenticatedUser,
    *,
    closing_year: int,
    require_authz: bool = True,
    today: date | None = None,
) -> tuple[AccrualBatchResult, AccrualBatchResult | None]:
    """Run closing-year expiry BEFORE the first credit of the next year.

    The credit is None when ordinary leave is given on a later day of January, or was removed. The daily job gives it then.
    """
    if require_authz:
        require_permission(actor, LEAVE_MANAGE_PERMISSION)
    expiry_result = run_year_end_expiry(actor, year=closing_year, require_authz=False, today=today)
    today = today or today_ist()
    new_year = date(closing_year + 1, 1, 1)
    credited = None
    for type_id, policy in _policies():
        period = period_for_date(credit_rule(policy, new_year).every, new_year)
        if credit_day_of(period, policy["leave_credit_day"]) > today or not is_scheduled(policy, new_year):
            continue
        result = run_leave_credit(actor, period=period, leave_type_id=type_id, require_authz=False, today=today)
        credited = result if type_id is None else credited
    return expiry_result, credited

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
from apps.hrms.queries import ledger as ledger_queries
from apps.hrms.services.leave_rules import (
    LEAVE_MANAGE_PERMISSION,
    calculate_year_end_expiry,
    credit_rule,
    overlapping_periods,
    period_bounds,
    period_for_date,
    quantize_days,
    today_ist,
    year_end_cutoff_utc,
)
from apps.people.queries.team_settings import get_company

# A missed credit can still be credited within a year. Ledger rows cannot be deleted if one is wrong.
MAX_CREDIT_DELAY = timedelta(days=366)


@dataclass(frozen=True, slots=True)
class AccrualBatchResult:
    period: str
    processed_employees: int
    created_entries: int
    skipped_entries: int


@audited_transaction
def run_leave_credit(
    actor: AuthenticatedUser,
    *,
    period: str,
    require_authz: bool = True,
    today: date | None = None,
) -> AccrualBatchResult:
    """Credit each eligible employee their days for one period idempotently: 2027-04, 2027-Q2, 2027-H1 or 2027."""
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
    rule = credit_rule(get_company(), period_start)
    expected = period_for_date(rule.every, period_start)
    if period != expected:
        raise HttpError(400, f"This does not match how often leave is given. Use {expected}")

    # The ledger forbids zero-day rows, so people whose team earns nothing are left out.
    eligible = [
        {**emp, "days": days} for emp in employee_queries.list_eligible_employees_for_period(period_start, period_end)
        if (days := rule.days if emp["team_leave_days"] is None else emp["team_leave_days"]) > 0
    ]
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
        )
        if inserted is None:
            skipped += 1
            continue
        created += 1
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
            },
        )

    return AccrualBatchResult(
        period=period,
        processed_employees=len(eligible),
        created_entries=created,
        skipped_entries=skipped,
    )


def period_starting(day: date) -> str | None:
    """The period that leave is credited for on this day, if one starts then."""
    period = period_for_date(credit_rule(get_company(), day).every, day)
    return period if period_bounds(period)[0] == day else None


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

    for emp in eligible:
        locked = employee_queries.get_employee_for_update(emp["id"])
        if locked is None:
            continue
        carry_limit = emp["leave_carry_limit"]
        closing_balance = ledger_queries.get_employee_balance(emp["id"], before_utc=cutoff_utc)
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
        )
        if inserted is None:
            skipped += 1
            continue
        created += 1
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
) -> tuple[AccrualBatchResult, AccrualBatchResult]:
    """Run closing-year expiry BEFORE the first credit of the next year."""
    if require_authz:
        require_permission(actor, LEAVE_MANAGE_PERMISSION)
    expiry_result = run_year_end_expiry(actor, year=closing_year, require_authz=False, today=today)
    q1_result = run_leave_credit(actor, period=period_starting(date(closing_year + 1, 1, 1)), require_authz=False, today=today)
    return expiry_result, q1_result

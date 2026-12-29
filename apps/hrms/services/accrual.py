"""Idempotent quarterly leave credit and year-end carry-forward/expiry services."""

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
from apps.hrms.queries import settings as settings_queries
from apps.hrms.services.leave_rules import (
    LEAVE_MANAGE_PERMISSION,
    calculate_year_end_expiry,
    quarter_bounds,
    quantize_days,
    today_ist,
    year_end_cutoff_utc,
)

# A missed quarter can still be credited within a year. Ledger rows cannot be deleted if one is wrong.
MAX_CREDIT_DELAY = timedelta(days=366)


@dataclass(frozen=True, slots=True)
class AccrualBatchResult:
    period: str
    processed_employees: int
    created_entries: int
    skipped_entries: int


@audited_transaction
def run_quarterly_credit(
    actor: AuthenticatedUser,
    *,
    period: str,
    require_authz: bool = True,
    today: date | None = None,
) -> AccrualBatchResult:
    """Credit settings.leave_days_per_quarter to all eligible employees for YYYY-Qn idempotently."""
    if require_authz:
        require_permission(actor, LEAVE_MANAGE_PERMISSION)

    try:
        period_start, period_end = quarter_bounds(period)
    except ValueError as exc:
        raise HttpError(400, str(exc)) from exc
    today = today or today_ist()
    if period_start > today:
        raise HttpError(400, "This quarter has not started yet")
    if period_start < today - MAX_CREDIT_DELAY:
        raise HttpError(400, "This quarter is too old to credit. Use a correction instead")

    policy = settings_queries.get_leave_settings()
    credit_days = quantize_days(int(policy["leave_days_per_quarter"]))
    if credit_days <= Decimal("0.00"):
        return AccrualBatchResult(period=period, processed_employees=0, created_entries=0, skipped_entries=0)

    eligible = employee_queries.list_eligible_employees_for_period(period_start, period_end)
    created = 0
    skipped = 0

    for emp in eligible:
        locked = employee_queries.get_employee_for_update(emp["id"])
        if locked is None:
            continue
        inserted = ledger_queries.insert_quarter_credit_if_absent(
            employee_id=emp["id"],
            days=credit_days,
            period=period,
            note=f"Quarterly leave credit ({period})",
            created_by=actor.id,
        )
        if inserted is None:
            skipped += 1
            continue
        created += 1
        record_event(
            actor_id=actor.id,
            action="leave_entry.quarter_credited",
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


@audited_transaction
def run_year_end_expiry(
    actor: AuthenticatedUser,
    *,
    year: int,
    require_authz: bool = True,
    today: date | None = None,
) -> AccrualBatchResult:
    """Expire unused balance above settings.leave_carry_limit for leave year YYYY idempotently.

    Skips inserting a row when excess is zero because leave_entries forbids zero-day rows.
    """
    if require_authz:
        require_permission(actor, LEAVE_MANAGE_PERMISSION)
    if year < 2000 or year > 2100:
        raise HttpError(400, "Invalid leave year")
    if year >= (today or today_ist()).year:
        raise HttpError(400, "This leave year has not ended yet")

    period = str(year)
    policy = settings_queries.get_leave_settings()
    carry_limit = int(policy["leave_carry_limit"])
    cutoff_utc = year_end_cutoff_utc(year)

    year_start = quarter_bounds(f"{year}-Q1")[0]
    year_end = quarter_bounds(f"{year}-Q4")[1]
    eligible = employee_queries.list_eligible_employees_for_period(year_start, year_end)

    created = 0
    skipped = 0

    for emp in eligible:
        locked = employee_queries.get_employee_for_update(emp["id"])
        if locked is None:
            continue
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
    """Run closing-year expiry BEFORE crediting (closing_year + 1)-Q1."""
    if require_authz:
        require_permission(actor, LEAVE_MANAGE_PERMISSION)
    expiry_result = run_year_end_expiry(actor, year=closing_year, require_authz=False, today=today)
    q1_result = run_quarterly_credit(actor, period=f"{closing_year + 1}-Q1", require_authz=False, today=today)
    return expiry_result, q1_result

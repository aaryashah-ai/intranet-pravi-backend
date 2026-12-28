"""Pure unit tests for leave business rules (no database required)."""

from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from apps.hrms.services.leave_rules import (
    IST,
    UTC,
    calculate_working_days,
    calculate_year_end_expiry,
    can_cancel_request,
    can_decide_request,
    count_working_days_elapsed,
    dates_overlap,
    is_employee_eligible_for_period,
    quarter_bounds,
    quarter_for_date,
    should_escalate,
    summarize_ledger,
    to_ist_date,
    validate_status_transition,
    year_end_cutoff_utc,
)


def test_working_days_excludes_weekends_and_holidays():
    # Mon Dec 21 .. Sun Dec 27, 2026; Dec 25 (Fri) is Christmas, Dec 26 (Sat) is a holiday on weekend.
    holidays = {
        date(2026, 12, 25): "Christmas",
        date(2026, 12, 26): "Boxing Day",
    }
    breakdown = calculate_working_days(date(2026, 12, 21), date(2026, 12, 27), holidays)

    assert breakdown.calendar_days == 7
    assert breakdown.working_days == Decimal("4.00")  # Mon, Tue, Wed, Thu
    assert breakdown.weekend_days == 2
    assert breakdown.holiday_days == 1  # Only weekday holiday counted separately
    assert breakdown.working_dates == (
        date(2026, 12, 21),
        date(2026, 12, 22),
        date(2026, 12, 23),
        date(2026, 12, 24),
    )


def test_working_days_weekend_only_returns_zero():
    breakdown = calculate_working_days(date(2026, 12, 26), date(2026, 12, 27), {})
    assert breakdown.working_days == Decimal("0.00")
    assert breakdown.weekend_days == 2


def test_working_days_rejects_inverted_range():
    with pytest.raises(ValueError, match="earlier"):
        calculate_working_days(date(2026, 12, 28), date(2026, 12, 27), {})


def test_ist_midnight_boundary_conversion():
    # 2026-12-31 19:00 UTC is 2027-01-01 00:30 IST
    utc_dt = datetime(2026, 12, 31, 19, 0, tzinfo=UTC)
    assert to_ist_date(utc_dt) == date(2027, 1, 1)
    assert year_end_cutoff_utc(2026) == datetime(2026, 12, 31, 18, 30, tzinfo=UTC)


def test_escalation_working_days_skips_weekends_and_holidays():
    # Submitted Friday 2026-12-18 11:00 IST -> Sat/Sun skipped -> Mon=1, Tue=2 -> escalates Tue
    requested_at = datetime(2026, 12, 18, 11, 0, tzinfo=IST)
    monday = datetime(2026, 12, 21, 10, 0, tzinfo=IST)
    tuesday = datetime(2026, 12, 22, 9, 0, tzinfo=IST)

    assert count_working_days_elapsed(requested_at, monday, []) == 1
    assert not should_escalate(requested_at, monday, 2, [])
    assert should_escalate(requested_at, tuesday, 2, [])

    # If Monday is a holiday, Tuesday is only 1 working day -> escalates Wednesday
    holidays = {date(2026, 12, 21)}
    wednesday = datetime(2026, 12, 23, 9, 0, tzinfo=IST)
    assert not should_escalate(requested_at, tuesday, 2, holidays)
    assert should_escalate(requested_at, wednesday, 2, holidays)


def test_quarter_and_year_end_expiry_math():
    assert quarter_for_date(date(2026, 1, 1)) == "2026-Q1"
    assert quarter_for_date(date(2026, 12, 31)) == "2026-Q4"
    assert quarter_bounds("2026-Q2") == (date(2026, 4, 1), date(2026, 6, 30))

    assert calculate_year_end_expiry(Decimal("20.00"), 14) == Decimal("-6.00")
    assert calculate_year_end_expiry(Decimal("14.00"), 14) == Decimal("0.00")
    assert calculate_year_end_expiry(Decimal("9.00"), 14) == Decimal("0.00")
    assert calculate_year_end_expiry(Decimal("-1.00"), 14) == Decimal("0.00")


def test_summarize_ledger_rollover_example():
    # 20 remaining -> -6 year_end_expiry + 7 Q1 credit = 21
    entries = [
        {"kind": "quarter_credit", "days": Decimal("7.00")},
        {"kind": "quarter_credit", "days": Decimal("7.00")},
        {"kind": "quarter_credit", "days": Decimal("7.00")},
        {"kind": "quarter_credit", "days": Decimal("7.00")},
        {"kind": "leave_taken", "days": Decimal("-8.00")},
        {"kind": "year_end_expiry", "days": Decimal("-6.00")},
        {"kind": "quarter_credit", "days": Decimal("7.00")},
    ]
    summary = summarize_ledger(entries, pending_days=Decimal("2.00"))
    assert summary.available_balance == Decimal("21.00")
    assert summary.total_credited == Decimal("35.00")
    assert summary.total_taken == Decimal("8.00")
    assert summary.total_expired == Decimal("6.00")
    assert summary.pending_days == Decimal("2.00")
    assert summary.remaining_after_pending == Decimal("19.00")


def test_status_transitions_and_authorization():
    assert validate_status_transition("pending", "approved")
    assert validate_status_transition("pending", "rejected")
    assert validate_status_transition("pending", "cancelled")
    assert validate_status_transition("approved", "cancelled")
    assert not validate_status_transition("rejected", "approved")
    assert not validate_status_transition("cancelled", "pending")

    # Self-approval is always forbidden, even for leave.manage
    assert not can_decide_request(
        actor_employee_id="emp-1",
        actor_permissions={"leave.manage"},
        request_employee_id="emp-1",
        request_approver_id="emp-1",
        request_escalated_at="2026-12-28T00:00:00Z",
    )
    # Assigned manager can decide non-escalated request
    assert can_decide_request(
        actor_employee_id="mgr-1",
        actor_permissions=set(),
        request_employee_id="emp-1",
        request_approver_id="mgr-1",
        request_escalated_at=None,
    )
    # HR with leave.manage cannot hijack non-escalated active manager's request
    assert not can_decide_request(
        actor_employee_id="hr-1",
        actor_permissions={"leave.manage"},
        request_employee_id="emp-1",
        request_approver_id="mgr-1",
        request_escalated_at=None,
        approver_is_active=True,
    )
    # HR with leave.manage can decide escalated request
    assert can_decide_request(
        actor_employee_id="hr-1",
        actor_permissions={"leave.manage"},
        request_employee_id="emp-1",
        request_approver_id="mgr-1",
        request_escalated_at="2026-12-28T00:00:00Z",
    )


def test_cancellation_overlap_and_eligibility():
    today = date(2026, 12, 28)
    assert can_cancel_request(
        actor_employee_id="emp-1",
        actor_permissions=set(),
        request_employee_id="emp-1",
        request_status="approved",
        request_from_day=date(2026, 12, 29),
        today=today,
    )
    assert not can_cancel_request(
        actor_employee_id="emp-1",
        actor_permissions=set(),
        request_employee_id="emp-1",
        request_status="approved",
        request_from_day=date(2026, 12, 28),
        today=today,
    )
    assert dates_overlap(date(2026, 12, 10), date(2026, 12, 12), date(2026, 12, 12), date(2026, 12, 15))
    assert not dates_overlap(date(2026, 12, 10), date(2026, 12, 12), date(2026, 12, 13), date(2026, 12, 15))
    assert is_employee_eligible_for_period(
        joined_on=date(2026, 3, 15),
        left_on=None,
        period_start=date(2026, 1, 1),
        period_end=date(2026, 3, 31),
    )
    assert not is_employee_eligible_for_period(
        joined_on=date(2026, 4, 1),
        left_on=None,
        period_start=date(2026, 1, 1),
        period_end=date(2026, 3, 31),
    )

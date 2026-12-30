"""Pure, authoritative leave business rules (timezone-safe in Asia/Kolkata).

Zero Django or database imports so all rules are fast and unit-testable in
isolation while acting as the single source of truth across HRMS services.
"""

from __future__ import annotations

from calendar import monthrange
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
import re
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
UTC = ZoneInfo("UTC")
LEAVE_MANAGE_PERMISSION = "leave.manage"

TWO_DP = Decimal("0.01")
HALF_DAY = Decimal("0.5")
QUARTER_PERIOD_RE = re.compile(r"^([0-9]{4})-Q([1-4])$")
YEAR_PERIOD_RE = re.compile(r"^([0-9]{4})$")

ANNUAL_LEAVE = "leave"
BIRTHDAY_LEAVE = "birthday"
FULL_DAY = "full"
DAY_PART_LABELS = {"first_half": "first half", "second_half": "second half"}
MAX_BACKDATE_DAYS = 7

ALLOWED_LEAVE_STATUSES = frozenset({"pending", "approved", "rejected", "cancelled"})
ALLOWED_LEDGER_KINDS = frozenset({"quarter_credit", "leave_taken", "year_end_expiry", "correction"})

ALLOWED_STATUS_TRANSITIONS: dict[str, frozenset[str]] = {
    "pending": frozenset({"approved", "rejected", "cancelled"}),
    "approved": frozenset({"cancelled"}),
    "rejected": frozenset(),
    "cancelled": frozenset(),
}


def quantize_days(value: Decimal | int | float | str) -> Decimal:
    return Decimal(str(value)).quantize(TWO_DP, rounding=ROUND_HALF_UP)


def today_ist(now: datetime | None = None) -> date:
    if now is None:
        return datetime.now(tz=IST).date()
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    return now.astimezone(IST).date()


def to_ist_date(value: datetime | date) -> date:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(IST).date()
    return value


def is_weekend(day: date) -> bool:
    return day.weekday() >= 5  # Saturday=5, Sunday=6


@dataclass(frozen=True, slots=True)
class ExcludedDay:
    day: date
    reason: str  # "weekend" | "holiday"
    name: str | None = None


@dataclass(frozen=True, slots=True)
class WorkingDayBreakdown:
    from_day: date
    to_day: date
    calendar_days: int
    working_days: Decimal
    weekend_days: int
    holiday_days: int
    working_dates: tuple[date, ...]
    excluded_days: tuple[ExcludedDay, ...]


def _normalize_holidays(holidays: Mapping[date, str] | Collection[date]) -> dict[date, str]:
    if isinstance(holidays, Mapping):
        return {d: str(name) for d, name in holidays.items()}
    return {d: "Holiday" for d in holidays}


def calculate_working_days(
    from_day: date,
    to_day: date,
    holidays: Mapping[date, str] | Collection[date],
    day_part: str = FULL_DAY,
) -> WorkingDayBreakdown:
    """Calculate working days between inclusive dates in the Asia/Kolkata calendar."""
    if to_day < from_day:
        raise ValueError("End date cannot be earlier than start date.")
    if day_part != FULL_DAY and from_day != to_day:
        raise ValueError("Half-day leave is for one day.")

    holiday_map = _normalize_holidays(holidays)
    working_dates: list[date] = []
    excluded_days: list[ExcludedDay] = []
    weekend_count = 0
    weekday_holiday_count = 0

    current = from_day
    while current <= to_day:
        if is_weekend(current):
            weekend_count += 1
            holiday_name = holiday_map.get(current)
            label = f"Weekend ({holiday_name})" if holiday_name else current.strftime("%A")
            excluded_days.append(ExcludedDay(day=current, reason="weekend", name=label))
        elif current in holiday_map:
            weekday_holiday_count += 1
            excluded_days.append(ExcludedDay(day=current, reason="holiday", name=holiday_map[current]))
        else:
            working_dates.append(current)
        current += timedelta(days=1)

    calendar_days = (to_day - from_day).days + 1
    return WorkingDayBreakdown(
        from_day=from_day,
        to_day=to_day,
        calendar_days=calendar_days,
        working_days=quantize_days(len(working_dates) * (Decimal(1) if day_part == FULL_DAY else HALF_DAY)),
        weekend_days=weekend_count,
        holiday_days=weekday_holiday_count,
        working_dates=tuple(working_dates),
        excluded_days=tuple(excluded_days),
    )


def count_working_days_elapsed(
    start_at: datetime,
    end_at: datetime,
    holidays: Collection[date],
) -> int:
    """Count full IST working days elapsed strictly after start_at's date up to end_at's date."""
    start_date = to_ist_date(start_at)
    end_date = to_ist_date(end_at)
    if end_date <= start_date:
        return 0

    holiday_set = set(holidays)
    elapsed = 0
    current = start_date + timedelta(days=1)
    while current <= end_date:
        if not is_weekend(current) and current not in holiday_set:
            elapsed += 1
        current += timedelta(days=1)
    return elapsed


def should_escalate(
    requested_at: datetime,
    now: datetime,
    escalate_after_days: int,
    holidays: Collection[date],
) -> bool:
    if escalate_after_days <= 0:
        raise ValueError("escalate_after_days must be positive.")
    return count_working_days_elapsed(requested_at, now, holidays) >= escalate_after_days


def quarter_for_date(day: date) -> str:
    quarter = ((day.month - 1) // 3) + 1
    return f"{day.year}-Q{quarter}"


def parse_quarter_period(period: str) -> tuple[int, int]:
    match = QUARTER_PERIOD_RE.match(period)
    if not match:
        raise ValueError(f"Invalid quarter period '{period}'. Expected YYYY-Q1..Q4.")
    return int(match.group(1)), int(match.group(2))


def quarter_bounds(period: str) -> tuple[date, date]:
    year, quarter = parse_quarter_period(period)
    start_month = (quarter - 1) * 3 + 1
    start_day = date(year, start_month, 1)
    if quarter == 4:
        end_day = date(year, 12, 31)
    else:
        end_day = date(year, start_month + 3, 1) - timedelta(days=1)
    return start_day, end_day


def validate_year_period(period: str) -> int:
    match = YEAR_PERIOD_RE.match(period)
    if not match:
        raise ValueError(f"Invalid leave year '{period}'. Expected YYYY.")
    return int(match.group(1))


def year_end_cutoff_utc(year: int) -> datetime:
    """Exact UTC instant corresponding to YYYY+1-01-01 00:00:00 Asia/Kolkata (exclusive)."""
    return datetime(year + 1, 1, 1, 0, 0, 0, tzinfo=IST).astimezone(UTC)


def calculate_year_end_expiry(year_end_balance: Decimal, carry_limit: int) -> Decimal:
    """Return negative year_end_expiry delta (or 0.00 when within carry_limit)."""
    if carry_limit < 0:
        raise ValueError("carry_limit cannot be negative.")
    balance = quantize_days(year_end_balance)
    limit = quantize_days(carry_limit)
    if balance <= limit:
        return Decimal("0.00")
    return (limit - balance).quantize(TWO_DP, rounding=ROUND_HALF_UP)


@dataclass(frozen=True, slots=True)
class LedgerSummary:
    available_balance: Decimal
    total_credited: Decimal
    total_taken: Decimal
    total_expired: Decimal
    total_corrections: Decimal
    pending_days: Decimal
    remaining_after_pending: Decimal


def summarize_ledger(
    entries: Iterable[Mapping[str, object]],
    *,
    pending_days: Decimal = Decimal("0.00"),
) -> LedgerSummary:
    """Summarize append-only ledger entries matching 0001_initial.sql sign conventions."""
    credited = Decimal("0.00")
    taken = Decimal("0.00")
    expired = Decimal("0.00")
    corrections = Decimal("0.00")
    total = Decimal("0.00")

    for entry in entries:
        kind = str(entry["kind"])
        days = quantize_days(entry["days"])  # type: ignore[arg-type]
        if kind not in ALLOWED_LEDGER_KINDS:
            raise ValueError(f"Unknown ledger entry kind: {kind}")
        total += days
        if kind == "quarter_credit":
            credited += days
        elif kind == "leave_taken":
            taken += abs(days)
        elif entry.get("is_refund"):
            taken -= days  # Approved leave that was withdrawn was not taken.
        elif kind == "year_end_expiry":
            expired += abs(days)
        elif kind == "correction":
            corrections += days

    pending = quantize_days(pending_days)
    available = quantize_days(total)
    return LedgerSummary(
        available_balance=available,
        total_credited=quantize_days(credited),
        total_taken=quantize_days(taken),
        total_expired=quantize_days(expired),
        total_corrections=quantize_days(corrections),
        pending_days=pending,
        remaining_after_pending=quantize_days(available - pending),
    )


def validate_status_transition(current_status: str, new_status: str) -> bool:
    allowed = ALLOWED_STATUS_TRANSITIONS.get(current_status)
    return allowed is not None and new_status in allowed


def can_decide_request(
    *,
    actor_employee_id: object,
    actor_permissions: Collection[str],
    request_employee_id: object,
    request_approver_id: object,
    request_escalated_at: object | None,
    approver_is_active: bool = True,
) -> bool:
    """Enforce approval rules. Self-approval is unconditionally forbidden."""
    if actor_employee_id is not None and actor_employee_id == request_employee_id:
        return False
    if actor_employee_id is not None and actor_employee_id == request_approver_id:
        return True
    if LEAVE_MANAGE_PERMISSION in actor_permissions:
        return request_escalated_at is not None or not approver_is_active
    return False


def can_cancel_request(
    *,
    actor_employee_id: object,
    actor_permissions: Collection[str],
    request_employee_id: object,
    request_status: str,
    request_from_day: date,
    today: date,
) -> bool:
    if request_status not in {"pending", "approved"}:
        return False
    is_owner = actor_employee_id is not None and actor_employee_id == request_employee_id
    is_manager = LEAVE_MANAGE_PERMISSION in actor_permissions

    if request_status == "pending":
        return is_owner or is_manager
    if is_owner:
        # Even a leave manager cannot take back their own leave once it has started.
        return request_from_day > today
    return is_manager


def earliest_leave_start(today: date) -> date:
    return max(date(today.year, 1, 1), today - timedelta(days=MAX_BACKDATE_DAYS))


def birthday_in(year: int, date_of_birth: date) -> date:
    """The birthday in one year. Someone born on 29 February has 28 February in other years."""
    last_day = monthrange(year, date_of_birth.month)[1]
    return date(year, date_of_birth.month, min(date_of_birth.day, last_day))


def first_day_back(today: date, leaves: Iterable[tuple[date, date]], holidays: Collection[date]) -> date:
    """Return the first working day after today that no leave covers, so back-to-back leave counts as one."""
    periods = list(leaves)
    day = today + timedelta(days=1)
    while day.weekday() >= 5 or day in holidays or any(start <= day <= end for start, end in periods):
        day += timedelta(days=1)
    return day


def dates_overlap(start_a: date, end_a: date, start_b: date, end_b: date) -> bool:
    return start_a <= end_b and start_b <= end_a


def is_employee_eligible_for_period(
    *,
    joined_on: date,
    left_on: date | None,
    period_start: date,
    period_end: date,
) -> bool:
    """Eligible if employed on or before period_end and not left before period_start."""
    if joined_on > period_end:
        return False
    if left_on is not None and left_on < period_start:
        return False
    return True

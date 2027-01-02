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
from calendar import monthrange
from zoneinfo import ZoneInfo

from apps.common import permissions as P

IST = ZoneInfo("Asia/Kolkata")
UTC = ZoneInfo("UTC")
LEAVE_MANAGE_PERMISSION = P.BALANCES_UPDATE
LEAVE_VIEW_PERMISSION = P.BALANCES_READ
LEAVE_REQUESTS_PERMISSION = P.LEAVE_REQUESTS_READ  # See everyone's requests. LEAVE_APPROVE decides them.
LEAVE_APPROVE_PERMISSION = P.LEAVE_APPROVE

TWO_DP = Decimal("0.01")
HALF_DAY = Decimal("0.5")
CREDIT_PERIOD_RE = re.compile(r"^([0-9]{4})(?:-(?:(0[1-9]|1[0-2])|Q([1-4])|H([12])))?$")
# How often leave days are given, with the number of months in each period.
CREDIT_MONTHS = {"month": 1, "quarter": 3, "half_year": 6, "year": 12}
YEAR_PERIOD_RE = re.compile(r"^([0-9]{4})$")

ANNUAL_LEAVE = "leave"
BIRTHDAY_LEAVE = "birthday"
ANNIVERSARY_LEAVE = "anniversary"
# Credited on the date itself, never requested, and never taken from the balance.
SPECIAL_LEAVE_NAMES = {BIRTHDAY_LEAVE: "birthday", ANNIVERSARY_LEAVE: "wedding anniversary"}
FULL_DAY = "full"
DAY_PART_LABELS = {"first_half": "first half", "second_half": "second half"}
MAX_BACKDATE_DAYS = 7
# Leave policy 4.2, until a super admin changes it: the second and fourth Saturday of each month are off.
DEFAULT_SATURDAYS_OFF = (2, 4)

# Leave policy 2.1 and 5.6: who it covers.
CONSULTANT, SUPPORT, INTERN, SHORT_INTERN = "consultant", "support", "intern", "short_intern"
NOT_COVERED = frozenset({SUPPORT, SHORT_INTERN})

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


def is_weekend(day: date, saturdays_off: Collection[int] = DEFAULT_SATURDAYS_OFF) -> bool:
    """Sunday, or a Saturday that is a weekly off: the first to the fifth of its month."""
    return day.weekday() == 6 or (day.weekday() == 5 and (day.day - 1) // 7 + 1 in saturdays_off)


def is_covered(leave_group: str) -> bool:
    return leave_group not in NOT_COVERED


def may_ask_per_occasion(standard: str | None, leave_group: str) -> bool:
    """Leave without a balance. Maternity leave is a legal right, so it is open to everyone."""
    if standard == "maternity":
        return True
    if not is_covered(leave_group):
        return False
    return not (standard == "wfh" and leave_group == INTERN)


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
    # Only true when that day is a working day. Half of a day off is nothing.
    starts_midday: bool = False
    ends_midday: bool = False


def _normalize_holidays(holidays: Mapping[date, str] | Collection[date]) -> dict[date, str]:
    if isinstance(holidays, Mapping):
        return {d: str(name) for d, name in holidays.items()}
    return {d: "Holiday" for d in holidays}


def calculate_working_days(
    from_day: date,
    to_day: date,
    holidays: Mapping[date, str] | Collection[date],
    day_part: str = FULL_DAY,
    starts_midday: bool = False,
    ends_midday: bool = False,
    saturdays_off: Collection[int] = DEFAULT_SATURDAYS_OFF,
) -> WorkingDayBreakdown:
    """Calculate working days between inclusive dates in the Asia/Kolkata calendar.

    day_part is for one day. Leave of more days can start at midday on its first day and end at midday on its last.
    """
    if to_day < from_day:
        raise ValueError("End date cannot be earlier than start date.")
    if day_part != FULL_DAY and from_day != to_day:
        raise ValueError("Half-day leave is for one day.")
    if (starts_midday or ends_midday) and from_day == to_day:
        raise ValueError("Leave that starts or ends at midday needs more than one day.")

    holiday_map = _normalize_holidays(holidays)
    working_dates: list[date] = []
    excluded_days: list[ExcludedDay] = []
    weekend_count = 0
    weekday_holiday_count = 0

    current = from_day
    while current <= to_day:
        if is_weekend(current, saturdays_off):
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
    starts_midday = starts_midday and from_day in working_dates
    ends_midday = ends_midday and to_day in working_dates
    halves = len(working_dates) if day_part != FULL_DAY else starts_midday + ends_midday
    return WorkingDayBreakdown(
        from_day=from_day,
        to_day=to_day,
        calendar_days=calendar_days,
        working_days=quantize_days(len(working_dates) - halves * HALF_DAY),
        weekend_days=weekend_count,
        holiday_days=weekday_holiday_count,
        working_dates=tuple(working_dates),
        excluded_days=tuple(excluded_days),
        starts_midday=starts_midday,
        ends_midday=ends_midday,
    )


def part_of_day(leave: Mapping, day: date) -> str | None:
    """How much of this day the leave covers. Without dates, the viewer may only know that the person is away."""
    if leave["from_day"] is not None and leave["day_part"] == FULL_DAY:
        if leave.get("starts_midday") and day == leave["from_day"]:
            return "second_half"
        if leave.get("ends_midday") and day == leave["to_day"]:
            return "first_half"
    return leave["day_part"]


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
        # Monday to Friday, whichever Saturdays are off: how long an approver has does not follow the weekly off.
        if current.weekday() < 5 and current not in holiday_set:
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


@dataclass(frozen=True, slots=True)
class CreditRule:
    days: Decimal
    every: str


def credit_rule(company: Mapping[str, object], day: date) -> CreditRule:
    """The company's leave days and schedule on this day. A new schedule waits for its start date."""
    starts = company["leave_next_from"]
    if starts is not None and day >= starts:
        return CreditRule(company["leave_next_days"], company["leave_next_every"])
    return CreditRule(company["leave_days"], company["leave_every"])


def period_for_date(every: str, day: date) -> str:
    """The name of the month, quarter, half year or year that holds this day."""
    number = (day.month - 1) // CREDIT_MONTHS[every] + 1
    return {"month": f"{day.year}-{number:02}", "quarter": f"{day.year}-Q{number}",
            "half_year": f"{day.year}-H{number}", "year": f"{day.year}"}[every]


def period_bounds(period: str) -> tuple[date, date]:
    match = CREDIT_PERIOD_RE.match(period)
    if not match or int(match[1]) < 1:
        raise ValueError(f"Invalid period '{period}'. Expected 2027-04, 2027-Q2, 2027-H1 or 2027.")
    every, number = next(((every, int(value)) for every, value in
                          zip(("month", "quarter", "half_year"), match.groups()[1:]) if value), ("year", 1))
    last_month = number * CREDIT_MONTHS[every]
    return (date(int(match[1]), last_month - CREDIT_MONTHS[every] + 1, 1),
            date(int(match[1]), last_month, monthrange(int(match[1]), last_month)[1]))


def credit_day_of(period: str, credit_day: int) -> date:
    """The day on which the days of this period are given: in its first month."""
    return period_bounds(period)[0].replace(day=credit_day)


def next_credit_day(policy: Mapping[str, object], today: date) -> date:
    """The next day on which leave is given, today included."""
    period = period_for_date(credit_rule(policy, today).every, today)
    day = credit_day_of(period, policy["leave_credit_day"])
    if day >= today:
        return day
    after = period_bounds(period)[1] + timedelta(days=1)  # A new schedule also starts on the first day of a period.
    return after.replace(day=policy["leave_credit_day"])


def overlapping_periods(period: str) -> list[str]:
    """Every period, of any length, that shares a day with this one. Nobody gets days for two of them."""
    start, end = period_bounds(period)
    months = [date(start.year, month, 1) for month in range(start.month, end.month + 1)]
    return sorted({period_for_date(every, month) for every in CREDIT_MONTHS for month in months})


def next_schedule_start(old: str, new: str, today: date) -> date:
    """The first day after today on which a period of both schedules starts, so no days are given twice or missed."""
    months = max(CREDIT_MONTHS[old], CREDIT_MONTHS[new])
    month = (today.month - 1) // months * months + months + 1
    return date(today.year + 1, 1, 1) if month > 12 else date(today.year, month, 1)


def unpaid_part(days: Decimal, left: Decimal) -> Decimal:
    """The days that the balance does not cover. app_recount_unpaid in migration 0026 does the same for waiting requests."""
    return quantize_days(days - min(days, max(left, Decimal(0))))


def validate_year_period(period: str) -> int:
    match = YEAR_PERIOD_RE.match(period)
    if not match:
        raise ValueError(f"Invalid leave year '{period}'. Expected YYYY.")
    return int(match.group(1))


def year_end_cutoff_utc(year: int) -> datetime:
    """Exact UTC instant corresponding to YYYY+1-01-01 00:00:00 Asia/Kolkata (exclusive)."""
    return datetime(year + 1, 1, 1, 0, 0, 0, tzinfo=IST).astimezone(UTC)


def part_of_period(days: Decimal, first: date, last: date, start: date, end: date) -> Decimal:
    """The share of days for the part first to last of the period start to end, to the nearest half day."""
    share = days * ((last - first).days + 1) / ((end - start).days + 1)
    return quantize_days((share * 2).quantize(Decimal(1), rounding=ROUND_HALF_UP) / 2)


def calculate_year_end_expiry(year_end_balance: Decimal, carry_limit: int | None) -> Decimal:
    """Return negative year_end_expiry delta (or 0.00 when within carry_limit). Without a limit everything stays."""
    if carry_limit is None:
        return Decimal("0.00")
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
    pending_days: Decimal  # Waiting requests, unpaid days included.
    remaining_after_pending: Decimal
    unpaid_days: Decimal  # Of approved leave.


def summarize_ledger(
    entries: Iterable[Mapping[str, object]],
    *,
    pending_days: Decimal = Decimal("0.00"),
    pending_unpaid: Decimal = Decimal("0.00"),
    unpaid_days: Decimal = Decimal("0.00"),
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
        remaining_after_pending=quantize_days(available - pending + pending_unpaid),
        unpaid_days=quantize_days(unpaid_days),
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
    if LEAVE_APPROVE_PERMISSION in actor_permissions:
        return request_escalated_at is not None or not approver_is_active
    return False


def needs_no_approval(role: str) -> bool:
    """Nobody stands above a super admin, so their leave counts as soon as they send it. The database checks this too."""
    return role == "super_admin"


def can_cancel_request(
    *,
    actor_employee_id: object,
    actor_permissions: Collection[str],
    request_employee_id: object,
    request_status: str,
    leave_type: str = ANNUAL_LEAVE,
    actor_role: str = "",
    taken_by_self_ahead: bool = False,
) -> bool:
    """The applicant only while the request waits. Approved leave needs someone else, see withdrawals.py. Super admins
    need no approval for their own leave, so they also end it themselves.

    Birthday and anniversary days are taken back by the people who can credit them. Someone who took the day
    themselves can also give it back before it comes.
    """
    if request_status not in {"pending", "approved"}:
        return False
    is_owner = actor_employee_id is not None and actor_employee_id == request_employee_id
    needed = LEAVE_APPROVE_PERMISSION if leave_type == ANNUAL_LEAVE else LEAVE_MANAGE_PERMISSION
    is_manager = needed in actor_permissions

    if request_status == "pending":
        return is_owner or is_manager
    if is_owner:
        return taken_by_self_ahead or (leave_type == ANNUAL_LEAVE and needs_no_approval(actor_role))
    return is_manager


def given_on_date(leave_type: Mapping[str, object], year: int) -> bool:
    """Whether a birthday or anniversary is a day off on the date itself in this year, instead of days in a balance."""
    if leave_type.get("special") is None:
        return False
    return bool(leave_type["on_date"]) == (date(year, 1, 1) >= leave_type["starts_on"])  # type: ignore[operator]


def is_scheduled(policy: Mapping[str, object], first: date) -> bool:
    """Whether days are given for the period that begins on this day. Ordinary leave has no first day."""
    if policy.get("special") is not None:
        return not given_on_date(policy, first.year)
    return policy.get("starts_on", first) <= first  # type: ignore[operator]


def earliest_leave_start(today: date) -> date:
    return max(date(today.year, 1, 1), today - timedelta(days=MAX_BACKDATE_DAYS))


def date_in_year(year: int, first: date) -> date:
    """A birthday or anniversary in one year. 29 February is 28 February in other years."""
    last_day = monthrange(year, first.month)[1]
    return date(year, first.month, min(first.day, last_day))


def first_day_back(today: date, leaves: Iterable[tuple[date, date]], holidays: Collection[date],
                   saturdays_off: Collection[int] = DEFAULT_SATURDAYS_OFF) -> date:
    """Return the first working day after today that no leave covers, so back-to-back leave counts as one."""
    periods = list(leaves)
    day = today + timedelta(days=1)
    while is_weekend(day, saturdays_off) or day in holidays or any(start <= day <= end for start, end in periods):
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

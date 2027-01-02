"""Typed Django Ninja request and response schemas for HRMS Leave Management."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from ninja import Schema
from pydantic import Field

from apps.people.api.schemas import CreditDay, LeaveEvery, LeaveNowOut

# Outside this range date arithmetic and SQL can fail. NUL cannot be stored in PostgreSQL text.
Day = Annotated[date, Field(ge=date(2000, 1, 1), le=date(2100, 12, 31))]
Year = Annotated[int, Field(ge=2000, le=2100)]
SpecialLeaveType = Literal["birthday", "anniversary"]
LeaveType = Literal["leave", "birthday", "anniversary"]
DayPart = Literal["full", "first_half", "second_half"]
LeaveAccess = Literal["own", "teammate", "manager", "hr"]
NO_NUL = r"^[^\x00]*$"
Text = Annotated[str, Field(max_length=1000, pattern=NO_NUL)]


class SpecialLeaveOut(Schema):
    """This year's birthday or wedding anniversary leave."""

    # day_off: on a weekend or holiday, so there is none this year. too_early: the wedding was this year.
    status: Literal["credited", "not_credited", "day_off", "no_date_of_birth", "no_wedding_date", "too_early", "on_birthday", "other_taken"]
    day: date | None  # This year's day. Never the year of birth or of the wedding.


class SpecialDayCreditIn(Schema):
    employee_id: UUID
    leave_type: SpecialLeaveType = "birthday"
    year: Year | None = None  # This year unless given.


class BirthdayOut(Schema):
    """A birthday or wedding anniversary, never with the year of birth or of the wedding."""

    employee_id: UUID
    employee_name: str
    day: date
    leave_type: SpecialLeaveType


class CalendarBirthdayOut(BirthdayOut):
    on_leave: bool  # They take the day off. Only the person and those who manage their leave are told.


class OwnDayOut(Schema):
    """What choosing a day means for the one asking, when it is their birthday or wedding anniversary."""

    leave_type: SpecialLeaveType | None
    status: Literal["none", "available", "used", "day_off", "closed", "has_leave"]
    used_on: date | None


class OwnDayIn(Schema):
    model_config = {"extra": "forbid"}
    day: Day


class TypeBalanceOut(Schema):
    leave_type_id: UUID
    name: str
    available_balance: Decimal
    total_credited: Decimal
    total_taken: Decimal
    pending_days: Decimal
    remaining_after_pending: Decimal
    unpaid_days: Decimal


class OccasionTypeOut(Schema):
    """A leave type without a balance."""

    leave_type_id: UUID
    name: str
    days: float  # The most each time. 0 sets no number.
    year_left: float | None  # Of this year's limit. Null without one.


class LeaveTypeOut(Schema):
    """A leave type next to ordinary leave. The numbers mean the same as in the leave policy."""

    id: UUID
    name: str
    special: SpecialLeaveType | None  # Set for birthday and wedding anniversary.
    on_date: bool  # One day off on the date itself. The numbers below are for when that is switched off.
    per_occasion: bool  # No balance: leave_days is the most days each time, and 0 sets no number.
    standard: Literal["bereavement", "maternity", "paternity", "wfh", "comp_off"] | None  # A type of the policy.
    year_limit: float | None  # Most days in a calendar year.
    other_way_until: date | None  # on_date was changed, and what was chosen before counts until this day.
    leave_days: float
    leave_every: LeaveEvery
    leave_now: LeaveNowOut | None
    leave_credit_day: int
    leave_next_credit: date | None  # Null with on_date or per_occasion.
    leave_carry_limit: int


class LeaveTypePatch(Schema):
    model_config = {"extra": "forbid"}
    name: Annotated[str, Field(max_length=60, pattern=NO_NUL)] | None = None
    leave_days: Annotated[float, Field(strict=True, ge=0, le=120, multiple_of=0.5)] | None = None
    leave_every: LeaveEvery | None = None
    leave_credit_day: CreditDay | None = None
    leave_carry_limit: Annotated[int, Field(strict=True, ge=0, le=120)] | None = None
    on_date: Annotated[bool, Field(strict=True)] | None = None  # Only for birthday and wedding anniversary.
    year_limit: Annotated[float, Field(strict=True, ge=0, le=366, multiple_of=0.5)] | None = None  # Only where there is one.


class LeaveTypeIn(Schema):
    model_config = {"extra": "forbid"}
    name: Annotated[str, Field(max_length=60, pattern=NO_NUL)]
    leave_days: Annotated[float, Field(strict=True, ge=0, le=120, multiple_of=0.5)]
    leave_every: LeaveEvery
    leave_credit_day: CreditDay = 1
    leave_carry_limit: Annotated[int, Field(strict=True, ge=0, le=120)] = 0
    starts: Literal["now", "next"] = "now"  # Whether everyone gets the days of the current period at once.


class ApproverOut(Schema):
    employee_id: UUID | None  # Null for a super admin, whose leave needs no approval.
    name: str | None
    with_hr: bool  # Anyone who may approve leave requests can decide.


class LeaveBalanceOut(Schema):
    employee_id: UUID
    leave_is_active: bool  # False when ordinary leave was removed, and only types counts.
    available_balance: Decimal
    annual_entitlement: Decimal
    credit_days: Decimal  # Given each month, quarter, half year or year, as credit_every says.
    credit_every: LeaveEvery
    carry_limit: Decimal | None  # Null carries every unused day over.
    total_credited: Decimal
    total_taken: Decimal
    total_expired: Decimal
    total_corrections: Decimal
    pending_days: Decimal
    remaining_after_pending: Decimal
    unpaid_days: Decimal  # Of approved leave.
    types: list[TypeBalanceOut]  # The numbers above are ordinary leave.
    occasion_types: list[OccasionTypeOut]
    # Null when only the balance may be seen, or when it is not given on the date itself this year.
    birthday_leave: SpecialLeaveOut | None
    anniversary_leave: SpecialLeaveOut | None


class LeaveBalanceRowOut(Schema):
    employee_id: UUID
    employee_name: str
    job_title: str
    team_id: UUID | None
    team_name: str | None
    leave_is_active: bool
    available_balance: Decimal
    total_taken: Decimal
    pending_days: Decimal
    remaining_after_pending: Decimal
    unpaid_days: Decimal
    types: list[TypeBalanceOut]


class ExcludedDayOut(Schema):
    day: date
    reason: str
    name: str | None = None


class WorkingDayPreviewIn(Schema):
    from_day: Day
    to_day: Day
    day_part: DayPart = "full"
    starts_midday: bool = False
    ends_midday: bool = False
    leave_type_id: UUID | None = None


class LeavePartIn(Schema):
    from_day: Day
    to_day: Day
    day_part: DayPart = "full"  # A half, for a request of one full day.


class LeavePartOut(Schema):
    working_days: Decimal
    unpaid_days: Decimal


class WorkingDayPreviewOut(Schema):
    from_day: date
    to_day: date
    calendar_days: int
    working_days: Decimal
    unpaid_days: Decimal  # What the balance does not cover.
    weekend_days: int
    holiday_days: int
    working_dates: list[date]
    excluded_days: list[ExcludedDayOut]


class HolidayIn(Schema):
    day: Day
    name: Annotated[str, Field(max_length=120, pattern=NO_NUL)]


class HolidayOut(Schema):
    id: UUID
    day: date
    name: str


class CcEmployeeOut(Schema):
    employee_id: UUID
    name: str


class AuditEventOut(Schema):
    id: UUID
    actor_id: UUID | None
    action: str
    old_value: dict | None = None
    new_value: dict | None = None
    at: datetime


class LeaveRequestCreateIn(Schema):
    leave_type: Literal["leave"] = "leave"  # Birthdays and anniversaries are credited, never requested.
    leave_type_id: UUID | None = None  # One of /leave/types. Without it, ordinary leave.
    accept_unpaid: Annotated[Decimal, Field(ge=0, le=400)] = Decimal(0)  # How many unpaid days the applicant agreed to.
    from_day: Day
    to_day: Day
    day_part: DayPart = "full"  # Half a day needs the same first and last day.
    starts_midday: bool = False  # Leave of more than one day, from the second half of the first day
    ends_midday: bool = False  # and until the first half of the last day.
    reason: Text
    cc_employee_ids: Annotated[list[UUID], Field(max_length=10)] = []


class LeaveDocumentOut(Schema):
    id: UUID
    file_name: str
    mime_type: str
    size_bytes: int
    uploaded_at: datetime


class LeaveWithdrawalOut(Schema):
    """The latest request to withdraw this approved leave."""
    id: UUID
    status: Literal["pending", "approved", "rejected"]
    reason: str
    approver_id: UUID
    approver_name: str
    escalated_at: datetime | None
    requested_at: datetime
    decided_by_name: str | None
    decided_at: datetime | None
    decision_note: str | None


class LeaveRequestSummaryOut(Schema):
    id: UUID
    employee_id: UUID
    employee_name: str | None = None
    employee_job_title: str | None = None
    leave_type: LeaveType
    from_day: date
    to_day: date
    day_part: DayPart
    starts_midday: bool
    ends_midday: bool
    days: Decimal
    status: str
    approver_id: UUID | None  # Null when the leave needed no approval.
    approver_name: str | None = None
    escalated_at: datetime | None = None
    decided_by: UUID | None = None
    decided_by_name: str | None = None
    requested_at: datetime
    decided_at: datetime | None = None
    leave_type_id: UUID | None = None
    leave_type_name: str | None = None  # Null for ordinary leave.
    unpaid_days: Decimal | None = None
    # Set when only part was approved. from_day, to_day and days are then that part.
    asked_from_day: date | None = None
    asked_to_day: date | None = None
    asked_days: Decimal | None = None
    # Only in lists. Null after a change, when they are not read again.
    documents: list[LeaveDocumentOut] | None = None
    withdrawal: LeaveWithdrawalOut | None = None  # Also null for people who are only copied.


class LeaveRequestDetailOut(Schema):
    id: UUID
    employee_id: UUID
    employee_name: str
    employee_job_title: str
    employee_team_id: UUID | None = None
    leave_type: LeaveType
    from_day: date
    to_day: date
    day_part: DayPart
    starts_midday: bool
    ends_midday: bool
    days: Decimal
    reason: str | None
    status: str
    approver_id: UUID | None  # Null when the leave needed no approval.
    approver_name: str | None
    approver_is_active: bool | None
    escalated_at: datetime | None = None
    decided_by: UUID | None = None
    decided_by_name: str | None = None
    decision_note: str | None = None
    requested_at: datetime
    decided_at: datetime | None = None
    leave_type_id: UUID | None = None
    leave_type_name: str | None = None  # Null for ordinary leave, and for people who are only copied.
    unpaid_days: Decimal | None = None  # Null for people who are only copied.
    asked_from_day: date | None = None
    asked_to_day: date | None = None
    asked_days: Decimal | None = None
    cc_employees: list[CcEmployeeOut]
    documents: list[LeaveDocumentOut]  # Empty for people who are only copied.
    withdrawal: LeaveWithdrawalOut | None
    history: list[AuditEventOut]


class LeaveApprovalDetailOut(LeaveRequestDetailOut):
    applicant_available_balance: Decimal


class LeaveCancelIn(Schema):
    note: Text | None = None


class LeaveWithdrawIn(Schema):
    reason: Text


class LeaveApproveIn(Schema):
    decision_note: Text | None = None


class LeaveApproveRequestIn(LeaveApproveIn):
    """With both days only that part is approved, and decision_note says why."""
    from_day: Day | None = None
    to_day: Day | None = None
    day_part: DayPart = "full"  # A half, for a request of one full day.


class LeaveEmailAnswerIn(Schema):
    key: str = Field(max_length=500)


class LeaveRejectIn(Schema):
    decision_note: Text


class LeaveLedgerEntryOut(Schema):
    id: UUID
    employee_id: UUID
    days: Decimal
    kind: str
    leave_type_name: str | None = None  # Null for ordinary leave.
    period: str | None = None
    request_id: UUID | None = None
    note: str | None = None
    created_by: UUID
    created_at: datetime


class LeaveCorrectionIn(Schema):
    employee_id: UUID
    days: Annotated[Decimal, Field(ge=-60, le=60, decimal_places=2)]
    note: Text
    request_id: UUID | None = None
    leave_type_id: UUID | None = None


class CalendarLeaveItemOut(Schema):
    id: UUID
    employee_id: UUID
    employee_name: str
    job_title: str
    team_id: UUID | None = None
    # Null when the viewer's team rule hides the value.
    leave_type: LeaveType | None
    leave_type_name: str | None  # Null for ordinary leave, and for teammates.
    day_part: DayPart | None
    starts_midday: bool | None
    ends_midday: bool | None
    days: Decimal | None
    unpaid_days: Decimal | None  # Null for teammates.
    # Both are today when the viewer may only know who is away today. `days` is then null.
    from_day: date
    to_day: date
    status: str
    access: LeaveAccess
    working: bool  # Work from home: they are at work, not away.
    documents: list[LeaveDocumentOut]  # Only those the viewer may open.
    withdrawal: LeaveWithdrawalOut | None


class CalendarPersonOut(Schema):
    employee_id: UUID
    employee_name: str
    job_title: str
    team_id: UUID | None
    team_name: str | None
    access: LeaveAccess


class TeamMemberTodayOut(CalendarPersonOut):
    away: bool
    leave_type: LeaveType | None
    day_part: DayPart | None
    returns_on: date | None


class TeamTodayOut(Schema):
    day: date
    people: list[TeamMemberTodayOut]


class LeaveCalendarOut(Schema):
    from_day: date
    to_day: date
    saturdays_off: list[int]  # Which Saturdays of a month are off: 1 to 5.
    holidays: list[HolidayOut]
    # Everyone whose leave can appear here, also those without leave in these days.
    people: list[CalendarPersonOut]
    birthdays: list[CalendarBirthdayOut]
    leaves: list[CalendarLeaveItemOut]


class LeaveDashboardOut(Schema):
    balance: LeaveBalanceOut
    pending_requests: list[LeaveRequestSummaryOut]
    upcoming_approved: list[LeaveRequestSummaryOut]
    recent_requests: list[LeaveRequestSummaryOut]
    upcoming_holidays: list[HolidayOut]


class NotificationOut(Schema):
    id: UUID
    user_id: UUID
    kind: str
    title: str
    link: str
    read_at: datetime | None = None
    created_at: datetime


class JobCreditIn(Schema):
    period: str  # 2027-04, 2027-Q2, 2027-H1 or 2027, matching how often leave is given.


class JobYearEndIn(Schema):
    year: int
    with_q1: bool = False


class AccrualBatchOut(Schema):
    period: str
    processed_employees: int
    created_entries: int
    skipped_entries: int


class YearStartRolloverOut(Schema):
    expiry: AccrualBatchOut
    q1_credit: AccrualBatchOut | None = None


class EscalationResultOut(Schema):
    checked_count: int
    escalated_count: int
    escalated_request_ids: list[UUID]
    escalated_withdrawal_ids: list[UUID]

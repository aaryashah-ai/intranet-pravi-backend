"""Typed Django Ninja request and response schemas for HRMS Leave Management."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from ninja import Schema
from pydantic import Field

# Outside this range date arithmetic and SQL can fail. NUL cannot be stored in PostgreSQL text.
Day = Annotated[date, Field(ge=date(2000, 1, 1), le=date(2100, 12, 31))]
Year = Annotated[int, Field(ge=2000, le=2100)]
NO_NUL = r"^[^\x00]*$"
Text = Annotated[str, Field(max_length=1000, pattern=NO_NUL)]


class LeaveSettingsOut(Schema):
    leave_days_per_quarter: int
    leave_carry_limit: int
    escalate_after_days: int


class LeaveBalanceOut(Schema):
    employee_id: UUID
    available_balance: Decimal
    annual_entitlement: Decimal
    quarterly_credit_days: Decimal
    carry_limit: Decimal
    total_credited: Decimal
    total_taken: Decimal
    total_expired: Decimal
    total_corrections: Decimal
    pending_days: Decimal
    remaining_after_pending: Decimal


class ExcludedDayOut(Schema):
    day: date
    reason: str
    name: str | None = None


class WorkingDayPreviewIn(Schema):
    from_day: Day
    to_day: Day


class WorkingDayPreviewOut(Schema):
    from_day: date
    to_day: date
    calendar_days: int
    working_days: Decimal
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
    from_day: Day
    to_day: Day
    reason: Text
    cc_employee_ids: Annotated[list[UUID], Field(max_length=10)] = []


class LeaveRequestSummaryOut(Schema):
    id: UUID
    employee_id: UUID
    employee_name: str | None = None
    employee_job_title: str | None = None
    from_day: date
    to_day: date
    days: Decimal
    status: str
    approver_id: UUID
    approver_name: str | None = None
    escalated_at: datetime | None = None
    decided_by: UUID | None = None
    requested_at: datetime
    decided_at: datetime | None = None


class LeaveRequestDetailOut(Schema):
    id: UUID
    employee_id: UUID
    employee_name: str
    employee_job_title: str
    employee_team_id: UUID | None = None
    from_day: date
    to_day: date
    days: Decimal
    reason: str | None  # Hidden from people who are only copied.
    status: str
    approver_id: UUID
    approver_name: str
    approver_is_active: bool
    escalated_at: datetime | None = None
    decided_by: UUID | None = None
    decided_by_name: str | None = None
    decision_note: str | None = None
    requested_at: datetime
    decided_at: datetime | None = None
    cc_employees: list[CcEmployeeOut]
    history: list[AuditEventOut]


class LeaveApprovalDetailOut(LeaveRequestDetailOut):
    applicant_available_balance: Decimal


class LeaveCancelIn(Schema):
    note: Text | None = None


class LeaveApproveIn(Schema):
    decision_note: Text | None = None


class LeaveRejectIn(Schema):
    decision_note: Text


class LeaveLedgerEntryOut(Schema):
    id: UUID
    employee_id: UUID
    days: Decimal
    kind: str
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


class CalendarLeaveItemOut(Schema):
    id: UUID
    employee_id: UUID
    employee_name: str
    job_title: str
    team_id: UUID | None = None
    from_day: date
    to_day: date
    days: Decimal
    status: str


class LeaveCalendarOut(Schema):
    from_day: date
    to_day: date
    holidays: list[HolidayOut]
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


class JobQuarterCreditIn(Schema):
    period: str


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

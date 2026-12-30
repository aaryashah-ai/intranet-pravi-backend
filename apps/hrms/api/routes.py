"""Django Ninja router for HRMS Leave Management (mounted at /api/v1/hrms/)."""

from datetime import timedelta
from typing import Annotated
from uuid import UUID

from ninja import File, Router, Status
from ninja.files import UploadedFile
from pydantic import Field

from apps.common.db.rls import with_rls
from apps.common.services.files import file_response
from apps.hrms.api.schemas import (
    AccrualBatchOut,
    BirthdayCreditIn,
    Day,
    EscalationResultOut,
    HolidayIn,
    HolidayOut,
    JobQuarterCreditIn,
    JobYearEndIn,
    LeaveApprovalDetailOut,
    LeaveApproveIn,
    LeaveBalanceOut,
    LeaveCalendarOut,
    LeaveCancelIn,
    LeaveCorrectionIn,
    LeaveDashboardOut,
    LeaveDocumentOut,
    LeaveLedgerEntryOut,
    LeaveRejectIn,
    LeaveRequestCreateIn,
    LeaveRequestDetailOut,
    LeaveRequestSummaryOut,
    LeaveSettingsOut,
    LeaveType,
    NotificationOut,
    TeamTodayOut,
    WorkingDayPreviewIn,
    WorkingDayPreviewOut,
    Year,
    YearStartRolloverOut,
)
from apps.hrms.queries import settings as settings_queries
from apps.hrms.services import accrual as accrual_service
from apps.hrms.services import approvals as approval_service
from apps.hrms.services import calendar as calendar_service
from apps.hrms.services import documents as document_service
from apps.hrms.services import escalation as escalation_service
from apps.hrms.services import holidays as holiday_service
from apps.hrms.services import ledger as ledger_service
from apps.hrms.services import notifications as notification_service
from apps.hrms.services import requests as request_service
from apps.hrms.services.leave_rules import today_ist
from apps.people.api.schemas import LeaveNumbersPatch
from apps.people.services import team_settings

Offset = Annotated[int, Field(ge=0, le=100_000)]

router = Router(tags=["hrms-leave"])
router.add_decorator(with_rls)


@router.get("/leave/settings", response=LeaveSettingsOut)
def get_leave_settings(request):
    return settings_queries.get_leave_settings()


@router.patch("/leave/settings", response=LeaveSettingsOut)
def update_leave_settings(request, payload: LeaveNumbersPatch):
    """The company's leave numbers. The same values as in /people/team-settings/."""
    return team_settings.patch_company(request.auth, payload.model_dump(exclude_unset=True))


@router.get("/leave/dashboard", response=LeaveDashboardOut)
def get_leave_dashboard(request):
    today = today_ist()
    balance = ledger_service.get_balance_summary(request.auth)
    pending = request_service.list_requests(request.auth, scope="mine", status="pending", limit=20)
    upcoming_approved = request_service.list_requests(
        request.auth, scope="mine", status="approved", from_day=today, limit=10
    )
    recent = request_service.list_requests(request.auth, scope="mine", limit=10)
    upcoming_holidays = holiday_service.list_holidays(
        from_day=today, to_day=today + timedelta(days=90)
    )
    return {
        "balance": balance,
        "pending_requests": pending,
        "upcoming_approved": upcoming_approved,
        "recent_requests": recent,
        "upcoming_holidays": upcoming_holidays,
    }


@router.get("/leave/balance", response=LeaveBalanceOut)
def get_leave_balance(request, employee_id: UUID | None = None):
    return ledger_service.get_balance_summary(request.auth, employee_id=employee_id)


@router.post("/leave/calculate-days", response=WorkingDayPreviewOut)
def calculate_leave_days(request, payload: WorkingDayPreviewIn):
    return calendar_service.preview_working_days(
        request.auth, from_day=payload.from_day, to_day=payload.to_day, day_part=payload.day_part
    )


@router.get("/leave/requests", response=list[LeaveRequestSummaryOut])
def list_leave_requests(
    request,
    scope: str = "mine",
    employee_id: UUID | None = None,
    status: str | None = None,
    leave_type: LeaveType | None = None,
    from_day: Day | None = None,
    to_day: Day | None = None,
    limit: int = 50,
    offset: Offset = 0,
):
    return request_service.list_requests(
        request.auth,
        scope=scope,
        employee_id=employee_id,
        status=status,
        leave_type=leave_type,
        from_day=from_day,
        to_day=to_day,
        limit=limit,
        offset=offset,
    )


@router.post("/leave/requests", response={201: LeaveRequestSummaryOut})
def submit_leave_request(request, payload: LeaveRequestCreateIn):
    created = request_service.submit_leave_request(
        request.auth,
        from_day=payload.from_day,
        to_day=payload.to_day,
        day_part=payload.day_part,
        reason=payload.reason,
        cc_employee_ids=payload.cc_employee_ids,
    )
    return Status(201, created)


@router.get("/leave/requests/{request_id}", response=LeaveRequestDetailOut)
def get_leave_request_detail(request, request_id: UUID):
    return request_service.get_request_detail(request.auth, request_id=request_id)


@router.post("/leave/requests/{request_id}/cancel", response=LeaveRequestSummaryOut)
def cancel_leave_request(request, request_id: UUID, payload: LeaveCancelIn | None = None):
    note = payload.note if payload is not None else None
    return request_service.cancel_leave_request(request.auth, request_id=request_id, note=note)


@router.post("/leave/requests/{request_id}/documents", response={201: LeaveDocumentOut})
def add_leave_document(request, request_id: UUID, file: File[UploadedFile]):
    return Status(201, document_service.add_document(request.auth, request_id=request_id, upload=file))


@router.get("/leave/documents/{document_id}/content")
def get_leave_document(request, document_id: UUID, download: bool = False):
    document = document_service.open_document(request.auth, document_id=document_id)
    return file_response(document["content"], name=document["file_name"], mime_type=document["mime_type"], download=download)


@router.post("/leave/birthdays", response={201: LeaveRequestSummaryOut})
def credit_birthday_leave(request, payload: BirthdayCreditIn):
    return Status(201, request_service.credit_birthday_leave(
        request.auth, employee_id=payload.employee_id, year=payload.year))


@router.get("/leave/approvals", response=list[LeaveRequestSummaryOut])
def list_leave_approvals(
    request,
    status: str | None = "pending",
    limit: int = 50,
    offset: Offset = 0,
):
    return approval_service.list_approval_queue(
        request.auth, status=status, limit=limit, offset=offset
    )


@router.get("/leave/approvals/{request_id}", response=LeaveApprovalDetailOut)
def get_leave_approval_detail(request, request_id: UUID):
    return approval_service.get_approval_detail(request.auth, request_id=request_id)


@router.post("/leave/approvals/{request_id}/approve", response=LeaveRequestSummaryOut)
def approve_leave_request(request, request_id: UUID, payload: LeaveApproveIn | None = None):
    note = payload.decision_note if payload is not None else None
    return approval_service.approve_leave_request(
        request.auth, request_id=request_id, decision_note=note
    )


@router.post("/leave/approvals/{request_id}/reject", response=LeaveRequestSummaryOut)
def reject_leave_request(request, request_id: UUID, payload: LeaveRejectIn):
    return approval_service.reject_leave_request(
        request.auth, request_id=request_id, decision_note=payload.decision_note
    )


@router.get("/leave/ledger", response=list[LeaveLedgerEntryOut])
def list_leave_ledger(
    request,
    employee_id: UUID | None = None,
    year: Year | None = None,
    kind: str | None = None,
    limit: int = 50,
    offset: Offset = 0,
):
    return ledger_service.list_ledger_entries(
        request.auth,
        employee_id=employee_id,
        year=year,
        kind=kind,
        limit=limit,
        offset=offset,
    )


@router.post("/leave/ledger/corrections", response={201: LeaveLedgerEntryOut})
def create_leave_correction(request, payload: LeaveCorrectionIn):
    entry = ledger_service.create_correction(
        request.auth,
        employee_id=payload.employee_id,
        days=payload.days,
        note=payload.note,
        request_id=payload.request_id,
    )
    return Status(201, entry)


@router.get("/leave/calendar", response=LeaveCalendarOut)
def get_leave_calendar(
    request,
    from_day: Day,
    to_day: Day,
    team_id: UUID | None = None,
):
    return calendar_service.get_calendar_feed(
        request.auth, from_day=from_day, to_day=to_day, team_id=team_id
    )


@router.get("/leave/team-today", response=TeamTodayOut)
def get_team_today(request, team_id: UUID | None = None):
    return calendar_service.get_team_today(request.auth, team_id=team_id)


@router.get("/holidays", response=list[HolidayOut])
def list_holidays(
    request,
    year: Year | None = None,
    from_day: Day | None = None,
    to_day: Day | None = None,
):
    return holiday_service.list_holidays(year=year, from_day=from_day, to_day=to_day)


@router.post("/holidays", response={201: HolidayOut})
def create_holiday(request, payload: HolidayIn):
    created = holiday_service.create_holiday(request.auth, day=payload.day, name=payload.name)
    return Status(201, created)


@router.patch("/holidays/{holiday_id}", response=HolidayOut)
def update_holiday(request, holiday_id: UUID, payload: HolidayIn):
    return holiday_service.update_holiday(
        request.auth, holiday_id=holiday_id, day=payload.day, name=payload.name
    )


@router.delete("/holidays/{holiday_id}", response={204: None})
def delete_holiday(request, holiday_id: UUID):
    holiday_service.delete_holiday(request.auth, holiday_id=holiday_id)
    return Status(204, None)


@router.get("/notifications", response=list[NotificationOut])
def list_notifications(
    request,
    unread_only: bool = False,
    limit: int = 50,
    offset: Offset = 0,
):
    return notification_service.list_my_notifications(
        request.auth, unread_only=unread_only, limit=limit, offset=offset
    )


@router.post("/notifications/{notification_id}/read", response=NotificationOut)
def mark_notification_read(request, notification_id: UUID):
    return notification_service.mark_my_notification_read(
        request.auth, notification_id=notification_id
    )


@router.post("/leave/jobs/quarterly-credits", response=AccrualBatchOut)
def trigger_quarterly_credits(request, payload: JobQuarterCreditIn):
    res = accrual_service.run_quarterly_credit(request.auth, period=payload.period)
    return {
        "period": res.period,
        "processed_employees": res.processed_employees,
        "created_entries": res.created_entries,
        "skipped_entries": res.skipped_entries,
    }


@router.post("/leave/jobs/year-end", response=YearStartRolloverOut)
def trigger_year_end(request, payload: JobYearEndIn):
    if payload.with_q1:
        exp, q1 = accrual_service.run_year_start_rollover(
            request.auth, closing_year=payload.year
        )
        return {
            "expiry": {
                "period": exp.period,
                "processed_employees": exp.processed_employees,
                "created_entries": exp.created_entries,
                "skipped_entries": exp.skipped_entries,
            },
            "q1_credit": {
                "period": q1.period,
                "processed_employees": q1.processed_employees,
                "created_entries": q1.created_entries,
                "skipped_entries": q1.skipped_entries,
            },
        }

    exp = accrual_service.run_year_end_expiry(request.auth, year=payload.year)
    return {
        "expiry": {
            "period": exp.period,
            "processed_employees": exp.processed_employees,
            "created_entries": exp.created_entries,
            "skipped_entries": exp.skipped_entries,
        },
        "q1_credit": None,
    }


@router.post("/leave/jobs/escalate", response=EscalationResultOut)
def trigger_escalation(request):
    res = escalation_service.run_escalation_sweep(actor=request.auth)
    return {
        "checked_count": res.checked_count,
        "escalated_count": res.escalated_count,
        "escalated_request_ids": list(res.escalated_request_ids),
    }

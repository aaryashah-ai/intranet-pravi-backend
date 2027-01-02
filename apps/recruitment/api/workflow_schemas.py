from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from ninja import Schema
from pydantic import AwareDatetime, Field, StrictBool, StringConstraints
from apps.people.api.schemas import Input, Name, ShortText
from apps.recruitment.steps import Step

Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]
Subject = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
# What HR typed for the variables that are not filled in automatically, on one line each.
Variables = Annotated[dict[
    Annotated[str, StringConstraints(pattern=r'^[a-z][a-z0-9_]{0,39}$')],
    Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300, pattern=r'^[^\r\n\x00]+$')],
], Field(max_length=30)]
Body = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=10000)]
ReviewStatus = Literal['pending', 'done', 'withdrawn']


class ReviewSettingsPatch(Input):
    review_hours: int | None = Field(None, ge=1, le=720)
    # Hours after an interview without feedback. Null sends nothing.
    feedback_manager_hours: int | None = Field(None, ge=1, le=720)
    feedback_hr_hours: int | None = Field(None, ge=1, le=720)
    feedback_admin_hours: int | None = Field(None, ge=1, le=720)


class ReviewSettingsOut(Schema):
    review_hours: int
    feedback_manager_hours: int | None
    feedback_hr_hours: int | None
    feedback_admin_hours: int | None


class ReviewJob(Schema):
    id: UUID
    title: str
    department_id: UUID
    location: str


class ReviewShare(Input):
    reviewer_id: UUID
    application_ids: list[UUID] = Field(max_length=500)


class SelectedAssignment(Input):
    request_id: UUID
    shares: list[ReviewShare] = Field(min_length=1, max_length=50)


class AssignmentResult(Schema):
    batch_id: UUID
    assigned: int
    unchanged: int


class ReviewOut(Schema):
    id: UUID
    application_id: UUID
    reviewer_id: UUID
    assigned_by: UUID | None
    assigned_at: datetime
    due_at: datetime
    reminded_at: datetime | None
    batch_id: UUID
    status: ReviewStatus
    decision: str | None
    suggested_job_id: UUID | None
    reason: str | None
    decided_at: datetime | None


class ReviewDecision(Input):
    request_id: UUID
    decision: Literal['shortlist', 'not_shortlist', 'other_role']
    suggested_job_id: UUID | None = None
    reason: Note | None = None


class Move(Input):
    request_id: UUID
    application_ids: list[UUID] = Field(min_length=1, max_length=500)
    # Where the page showed them. The move is refused if somebody else was faster.
    from_step: Step
    round: int | None = Field(None, ge=1, le=6)
    to: Literal['screening_pending', 'schedule_pending', 'call_pending', 'on_hold', 'rejected', 'withdrawn', 'back']
    reason: Note | None = None


class ApprovalRequest(Input):
    request_id: UUID
    application_ids: list[UUID] = Field(min_length=1, max_length=500)
    approver_id: UUID


class ApprovalDecision(Input):
    request_id: UUID
    decision: Literal['approved', 'declined']
    reason: Note | None = None


class MoveResult(Schema):
    moved: int


class StepOut(Schema):
    step: Step


class OfferCall(Input):
    request_id: UUID
    outcome: Literal['communicated', 'no_answer', 'declined']
    reason: Note | None = None


class OfferCallOut(Schema):
    called_by: UUID
    called_at: datetime
    outcome: str


class OfferEmail(Input):
    request_id: UUID
    template_id: UUID | None = None
    subject: Subject
    body: Body
    values: Variables = {}


class OfferAnswer(Input):
    request_id: UUID
    answer: Literal['accepted', 'rejected']
    joining_on: date | None = None
    reason: Note | None = None


class Joining(Input):
    request_id: UUID
    result: Literal['joined', 'did_not_join', 'date']
    joining_on: date | None = None
    reason: Note | None = None


class StageHistory(Schema):
    id: int
    from_stage: str | None
    to_stage: str
    round: int | None
    changed_by: UUID | None
    reason: str | None
    changed_at: datetime


class JobMoveHistory(Schema):
    id: UUID
    from_job_id: UUID
    to_job_id: UUID
    moved_by: UUID
    moved_at: datetime


class HistoryOut(Schema):
    original_job_id: UUID
    stages: list[StageHistory]
    job_moves: list[JobMoveHistory]


class CallInput(Input):
    request_id: UUID
    outcome: Literal['connected', 'no_answer', 'call_back', 'not_interested']
    callback_at: AwareDatetime | None = None
    experience_years: Decimal | None = Field(None, ge=0, le=100, max_digits=5, decimal_places=2)
    current_pay: int | None = Field(None, ge=0, le=2147483647)
    current_pay_variable: int | None = Field(None, ge=0, le=2147483647)  # Part of current_pay. The rest is fixed.
    expected_pay: int | None = Field(None, ge=0, le=2147483647)
    expected_pay_variable: int | None = Field(None, ge=0, le=2147483647)
    notice_period_days: int | None = Field(None, ge=0, le=1095)
    can_join_from: date | None = None
    city: ShortText | None = None
    willing_to_relocate: StrictBool | None = None
    work_mode: ShortText | None = None
    other_offers: Note | None = None
    reason_for_moving: Note | None = None
    recommendation: Literal['proceed', 'reject'] | None = None
    approver_id: UUID | None = None  # Sends them straight to this person for approval.
    notes: Note | None = None


class CallOut(Schema):
    id: UUID
    application_id: UUID
    called_by: UUID
    called_at: datetime
    outcome: str
    callback_at: datetime | None
    experience_years: Decimal | None
    current_pay: int | None
    current_pay_variable: int | None
    expected_pay: int | None
    expected_pay_variable: int | None
    notice_period_days: int | None
    can_join_from: date | None
    city: str | None
    willing_to_relocate: bool | None
    work_mode: str | None
    other_offers: str | None
    reason_for_moving: str | None
    recommendation: str | None
    notes: str | None


class LatestCall(Schema):
    """What lists show from the last call with a candidate."""
    application_id: UUID
    expected_pay: int | None
    notice_period_days: int | None


class TemplateCreate(Input):
    key: Annotated[str, StringConstraints(pattern=r'^(?:candidate_rejection|candidate_on_hold|offer)(?:_[a-z0-9]+)*$', max_length=100)]
    name: Name
    subject: Subject
    body: Body


class TemplatePatch(Input):
    name: Name | None = None
    subject: Subject | None = None
    body: Body | None = None
    is_active: StrictBool | None = None


class TemplateOut(Schema):
    id: UUID
    key: str
    name: str
    subject: str
    body: str
    is_active: bool
    updated_by: UUID | None  # None for wording that comes with the system and was never edited.
    updated_at: datetime


class RejectionRequest(Input):
    request_id: UUID
    template_id: UUID
    values: Variables = {}


class EmailOut(Schema):
    id: UUID
    kind: Literal['rejection', 'on_hold', 'offer']
    created_by: UUID | None
    template_id: UUID | None
    to_email: str
    subject: str
    body: str
    status: str
    attempts: int
    created_at: datetime
    sent_at: datetime | None
    redacted_at: datetime | None  # Set once retention has removed the recipient, subject and body.


# Gmail cuts off emails that are longer than about this.
Html = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100000)]


class EmailDraft(Input):
    subject: Subject
    html: Html


class AutomaticEmailIn(EmailDraft):
    is_active: StrictBool = True


class PlaceholderOut(Schema):
    name: str
    label: str
    in_subject: bool


class AutomaticEmailOut(Schema):
    key: str
    name: str
    reader: Literal['candidate', 'interviewer', 'manager', 'hr', 'admin', 'joiner']
    subject: str
    html: str
    is_active: bool
    is_custom: bool
    updated_at: datetime | None
    default_subject: str
    default_html: str
    placeholders: list[PlaceholderOut]


class PreviewOut(Schema):
    subject: str
    html: str


class TestSentOut(Schema):
    sent_to: str


class ZipResume(Schema):
    file: str
    full_name: str
    email: str
    phone: str
    city: str
    experience_years: float | None
    notice_period_days: int | None
    class_10: str
    class_12: str
    degree: str
    masters: str
    skills: list[str]
    problem: str | None  # Why this file cannot be added.
    was_read: bool  # False for a scan, or when reading took too long: HR types the details.
    already_applied: bool


class ZipResumes(Schema):
    resumes: list[ZipResume]


class ImportRow(Input):
    full_name: Name
    email: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=254)]
    phone: ShortText | None = None
    city: ShortText | None = None
    experience_years: Decimal | None = Field(None, ge=0, le=100, max_digits=5, decimal_places=2)
    notice_period_days: int | None = Field(None, ge=0, le=1095)
    class_10: ShortText | None = None
    class_12: ShortText | None = None
    degree: ShortText | None = None
    masters: ShortText | None = None


class ZipPerson(ImportRow):
    skills: Annotated[list[Name], Field(max_length=50)] = []
    file: Annotated[str, StringConstraints(min_length=1, max_length=1000)]
    referred_by: UUID | None = None


ZipPeople = Annotated[list[ZipPerson], Field(min_length=1, max_length=50)]


class ZipResult(Schema):
    added: int
    already_applied: list[str]  # Names of the people who already applied for this job.


class ImportRowResult(Schema):
    row: int
    status: Literal['ready', 'imported', 'duplicate', 'invalid']
    email: str | None = None
    error: str | None = None


class ImportResult(Schema):
    dry_run: bool
    imported: int
    rows: list[ImportRowResult]

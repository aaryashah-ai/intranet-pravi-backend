from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID
from ninja import Schema
from pydantic import Field, StringConstraints, field_validator
from apps.people.api.schemas import Input, Name, ShortText, Page
from apps.recruitment.steps import Step

JobStatus = Literal['draft', 'open', 'on_hold', 'closed']
Platform = Literal['career_page', 'linkedin', 'indeed']
ChannelStatus = Literal['to_post', 'live', 'closed']
Source = Literal['career_page', 'linkedin', 'indeed', 'referral', 'email', 'import']
Slug = Annotated[str, StringConstraints(pattern=r'^[a-z0-9]+(?:-[a-z0-9]+)*$', max_length=120)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30000)]


class JobCreate(Input):
    slug: Slug
    title: Name
    department_id: UUID
    location: Name
    description: Description
    hiring_manager_id: UUID | None = None
    hr_owner_id: UUID | None = None
    status: JobStatus = 'draft'


class JobPatch(Input):
    title: Name | None = None
    department_id: UUID | None = None
    location: Name | None = None
    description: Description | None = None
    hiring_manager_id: UUID | None = None
    hr_owner_id: UUID | None = None
    status: JobStatus | None = None


class VersionCreate(JobCreate):
    """The same job opened again, with its own postings and candidates."""


class PublicJob(Schema):
    slug: str
    title: str
    location: str
    description: str  # Plain text, without signs of formatting.
    description_html: str  # The same with formatting. Safe to show: everything else is escaped.
    department_name: str


class JobOut(Schema):
    slug: str
    title: str
    location: str
    description: str  # As it was written, for the editor.
    department_name: str
    id: UUID
    department_id: UUID
    hiring_manager_id: UUID | None
    hr_owner_id: UUID | None
    version_of: UUID | None  # Empty on the first version.
    version_no: int
    status: JobStatus
    created_by: UUID
    created_at: datetime
    opened_at: datetime | None  # Empty while it was never open.
    closed_at: datetime | None
    candidate_count: int


class ChannelPatch(Input):
    status: ChannelStatus | None = None
    posting_url: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] | None = None


class PendingChannel(Schema):
    id: UUID
    job_id: UUID
    job_title: str
    platform: Platform
    application_path: str


class ChannelOut(Schema):
    id: UUID
    platform: Platform
    status: ChannelStatus
    tracking_code: str
    application_path: str
    posting_url: str | None
    posted_by: UUID | None
    posted_at: datetime | None


class ApplicationInput(Input):
    full_name: Name
    email: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=254)]
    phone: Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=40)]
    city: Name
    experience_years: Decimal = Field(ge=0, le=100, max_digits=5, decimal_places=2)
    notice_period_days: int = Field(ge=0, le=1095)
    class_10: Name
    class_12: Name
    degree: Name
    masters: ShortText | None = None
    consent: bool
    consent_version: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    bot_token: Annotated[str, StringConstraints(min_length=1, max_length=2048)]
    tracking_code: Annotated[str, StringConstraints(min_length=1, max_length=128)] | None = None

    @field_validator('consent')
    @classmethod
    def require_consent(cls, value):
        if value is not True:
            raise ValueError('Consent is required')
        return value


class IntakeAccepted(Schema):
    detail: str


class ConsentNotice(Schema):
    version: str
    text: str


class ResumeOut(Schema):
    id: UUID
    file_name: str
    mime_type: str
    size_bytes: int
    uploaded_at: datetime


class RetentionCandidate(Schema):
    candidate_id: UUID
    full_name: str
    delete_after: date
    applications: int
    last_applied_at: datetime | None
    application_id: UUID | None  # Their latest application, to open them.


class ApplicationOut(Schema):
    id: UUID
    candidate_id: UUID
    job_id: UUID
    job_title: str
    department_id: UUID
    department_name: str
    job_status: JobStatus
    job_location: str
    job_opened_at: datetime | None
    job_closed_at: datetime | None
    version_of: UUID | None
    version_no: int
    hr_owner_id: UUID | None
    hiring_manager_id: UUID | None
    channel: Source
    referred_by: UUID | None  # The employee who referred them.
    step: Step
    step_since: datetime
    round: int | None
    left_step: Step | None  # Where a rejected or withdrawn candidate returns to.
    # Who has the candidate now: employees, or the account of the HR person in charge. Empty means all of HR.
    holder_ids: list[UUID]
    reviewer_id: UUID | None  # Who is shortlisting them now.
    # The last question whether they may be interviewed: who was asked, and the answer.
    approver_id: UUID | None
    approval: Literal['pending', 'approved', 'declined'] | None
    approval_reason: str | None
    offer_call: str | None
    offer_called_at: datetime | None
    offer_email: str | None
    joining_on: date | None
    joined_at: datetime | None
    has_employee: bool  # Whether an employee account was made for them after they joined.
    onboarding_id: UUID | None  # Their open or finished onboarding form.
    onboarding_status: str | None
    applied_at: datetime
    updated_at: datetime
    full_name: str
    email: str | None  # Null once the candidate has been anonymized.
    phone: str | None
    city: str | None
    experience_years: Decimal | None
    notice_period_days: int | None
    class_10: str | None
    class_12: str | None
    degree: str | None
    masters: str | None
    skills: list[str]
    resumes: list[ResumeOut] = Field(default_factory=list)


class TodoOut(Schema):
    """One line of work for the signed-in person."""
    kind: Literal['applied', 'shortlist', 'screening', 'callback', 'screened', 'approval', 'schedule', 'interview', 'confirm', 'feedback',
                  'skip_request', 'decide', 'offer_call', 'offer_email', 'offer_email_failed', 'offer_answer', 'on_hold',
                  'joining', 'posting', 'onboarding_start', 'onboarding_help', 'onboarding_verify', 'onboarding_late', 'onboarding_document',
                  'onboarding_missing']
    job_id: UUID | None = None  # Onboarding lines belong to a person, not to a job.
    job_title: str
    version_no: int = 1
    versions: int = 1
    step: Step | None = None
    round: int | None = None
    onboarding_id: UUID | None = None
    count: int
    since: datetime
    # The candidate to open. For several people it is the one waiting longest.
    application_id: UUID | None = None
    candidate_name: str | None
    interview_id: UUID | None = None


class ApplicationDetail(ApplicationOut):
    consent_at: datetime | None
    consent_version: str | None
    delete_after: date

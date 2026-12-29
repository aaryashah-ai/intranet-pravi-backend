from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID
from ninja import Schema
from pydantic import Field, StringConstraints, field_validator
from apps.people.api.schemas import Input, Name, ShortText, Page

JobStatus = Literal['draft', 'open', 'on_hold', 'closed']
Platform = Literal['career_page', 'linkedin', 'indeed']
ChannelStatus = Literal['to_post', 'live', 'closed']
Stage = Literal['applied', 'in_review', 'shortlisted', 'screened', 'interviewing', 'offer',
                'hired', 'on_hold', 'rejected', 'withdrawn']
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
    status: JobStatus = 'draft'


class JobPatch(Input):
    title: Name | None = None
    department_id: UUID | None = None
    location: Name | None = None
    description: Description | None = None
    hiring_manager_id: UUID | None = None
    status: JobStatus | None = None


class PublicJob(Schema):
    slug: str
    title: str
    location: str
    description: str
    department_name: str


class JobOut(PublicJob):
    id: UUID
    department_id: UUID
    hiring_manager_id: UUID | None
    status: JobStatus
    created_by: UUID
    created_at: datetime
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


class ApplicationOut(Schema):
    id: UUID
    candidate_id: UUID
    job_id: UUID
    job_title: str
    department_id: UUID
    department_name: str
    channel: Source
    stage: Stage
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
    resumes: list[ResumeOut] = Field(default_factory=list)


class ApplicationDetail(ApplicationOut):
    consent_at: datetime | None
    consent_version: str | None
    delete_after: date

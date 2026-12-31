from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from ninja import Schema
from pydantic import Field, StrictBool, StringConstraints

from apps.people.api.schemas import Input, Name, Role

Email = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=254)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Key = Annotated[str, StringConstraints(min_length=20, max_length=400)]
CompanyName = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, pattern=r'^[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*$', max_length=64)]
Status = Literal['creating', 'needs_help', 'sent', 'to_verify', 'sent_back', 'done', 'stopped']
Kind = Literal['text', 'long_text', 'phone', 'date', 'choice', 'file']
Section = Literal['details', 'documents']  # The two forms.
Audience = Literal['everyone', 'experienced', 'freshers']


class Start(Input):
    """With an application the name and job title come from the ATS."""
    application_id: UUID | None = None
    full_name: Name | None = None
    job_title: Name | None = None
    contact_email: Email | None = None
    company_name: CompanyName  # The part before the @.
    create_google: StrictBool = True
    role: Role = 'employee'
    team_id: UUID | None = None
    manager_id: UUID | None = None
    is_experienced: StrictBool
    joining_on: date | None = None
    due_on: date | None = None


class Patch(Input):
    contact_email: Email | None = None
    joining_on: date | None = None
    team_id: UUID | None = None
    manager_id: UUID | None = None
    due_on: date | None = None
    role: Role = 'employee'


class Check(Input):
    answer_ids: list[UUID] = Field(min_length=1, max_length=100)
    state: Literal['open', 'ok', 'again']
    reason: Reason | None = None


class Verify(Input):
    joining_on: date | None = None  # Without it the planned day is used.


class TryAgain(Input):
    google_by_hand: StrictBool = False
    company_name: CompanyName | None = None


class Would(Schema):
    title: str
    detail: str


class FileOut(Schema):
    id: UUID
    file_name: str
    mime_type: str
    size_bytes: int


class AnswerOut(Schema):
    id: UUID
    section: Section
    fills: str | None
    label: str
    kind: Kind
    is_required: bool
    value: str | None
    later_on: date | None
    files: list[FileOut]
    state: Literal['open', 'ok', 'again']
    reason: str | None
    checked_by_name: str | None
    checked_at: datetime | None


class JoinerRow(Schema):
    id: UUID
    application_id: UUID | None
    is_practice: bool
    status: Status
    full_name: str
    job_title: str
    joining_on: date | None
    due_on: date
    required: int
    answered: int
    problem: str | None
    company_email: str
    submitted_at: datetime | None
    created_at: datetime


class ToStart(Schema):
    application_id: UUID
    full_name: str
    job_title: str
    joining_on: date | None


class Overview(Schema):
    practice: bool
    can_start: bool
    items: list[JoinerRow]
    to_start: list[ToStart]


class TeamChoice(Schema):
    id: UUID
    name: str
    department_id: UUID
    manager_id: UUID | None


class CandidateOut(Schema):
    full_name: str
    job_title: str
    contact_email: str | None
    joining_on: date | None
    suggested_email: str | None


class Setup(Schema):
    practice: bool
    teams: list[TeamChoice]
    company_domain: str
    candidate: CandidateOut | None


class Joiner(Schema):
    id: UUID
    application_id: UUID | None
    is_practice: bool
    status: Status
    full_name: str
    contact_email: str
    job_title: str
    joining_on: date | None
    team_id: UUID | None
    team_name: str | None
    manager_id: UUID | None
    manager_name: str | None
    is_experienced: bool
    due_on: date
    hr_name: str
    submitted_at: datetime | None
    company_email: str
    company_domain: str
    role: Role
    google_by_hand: bool
    google_id: str | None
    has_signed_in: bool
    problem: str | None
    verified_at: datetime | None
    done_at: datetime | None
    employee_id: UUID | None
    created_at: datetime
    can_create: bool
    answers: list[AnswerOut]


class Result(Schema):
    joiner: Joiner
    would: list[Would]  # Practice mode: what production would have done. Always empty in live mode.


class AddressOut(Schema):
    email: str | None
    free: bool
    checked_google: bool


class PathOut(Schema):
    path: str


# ---------- the two forms that HR edits ----------
class QuestionIn(Input):
    id: UUID | None = None
    section: Section
    label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    help: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = ''
    kind: Kind
    choices: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]] = Field(default_factory=list, max_length=20)
    is_required: StrictBool = False
    audience: Audience = 'everyone'
    may_come_later: StrictBool = False
    max_files: int = Field(1, ge=1, le=5)


class FormIn(Input):
    questions: list[QuestionIn] = Field(min_length=1, max_length=80)


class QuestionOut(Schema):
    id: UUID
    fills: str | None
    section: Section
    label: str
    help: str
    kind: Kind
    choices: list[str]
    is_required: bool
    audience: Audience
    may_come_later: bool
    max_files: int


# ---------- the page behind the first email ----------
class OpenLink(Input):
    key: Key


class Welcome(Schema):
    practice: bool
    full_name: str
    job_title: str
    joining_on: date | None
    due_on: date
    hr_name: str
    company_email: str
    by_hand: bool


class PasswordOut(Schema):
    password: str | None  # None when it was already shown.


# ---------- the forms, for the new joiner ----------
class OwnAnswer(Schema):
    id: UUID
    section: Section
    fills: str | None
    label: str
    help: str
    kind: Kind
    choices: list[str]
    is_required: bool
    may_come_later: bool
    max_files: int
    value: str | None
    later_on: date | None
    reason: str | None
    files: list[FileOut]
    can_change: bool
    is_corrected: bool


class Notice(Schema):
    version: str
    text: str


class OwnForms(Schema):
    practice: bool
    status: Status
    full_name: str
    job_title: str
    joining_on: date | None
    due_on: date
    hr_name: str
    submitted_at: datetime | None
    notice: Notice
    answers: list[OwnAnswer]


class AnswerIn(Input):
    value: Annotated[str, StringConstraints(max_length=4000)] | None = None
    later_on: date | None = None


class Submit(Input):
    notice_version: str
    agree: Literal[True]


class StatusOut(Schema):
    status: Status


# ---------- documents of people who work here ----------
class DocumentOut(Schema):
    id: UUID  # Of the answer. Files have their own.
    label: str
    help: str
    is_required: bool
    max_files: int
    later_on: date | None
    state: Literal['open', 'ok', 'again']
    reason: str | None
    files: list[FileOut]
    can_change: bool


class EmployeeDocuments(Schema):
    onboarding_id: UUID | None
    documents: list[DocumentOut]

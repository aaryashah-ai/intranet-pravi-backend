from datetime import datetime, time
from typing import Annotated, Literal
from uuid import UUID
from pydantic import Field, StrictBool, StrictInt, StringConstraints, field_validator, model_validator
from ninja import Schema
from apps.people.api.schemas import Input, Name

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class Question(Input):
    id: UUID
    label: Text
    kind: Literal['agreement', 'rating', 'yes_no', 'written']


class QuestionSet(Input):
    questions: list[Question] = Field(max_length=50)


class Round(QuestionSet):
    name: Name


class Configuration(Input):
    rounds: list[Round] = Field(min_length=1, max_length=6)
    reminder_time: time

    @model_validator(mode='after')
    def unique_questions(self):
        for item in self.rounds:
            ids = [q.id for q in item.questions]
            if len(ids) != len(set(ids)):
                raise ValueError('Question IDs must be unique within a round')
        if self.reminder_time.tzinfo or self.reminder_time.second or self.reminder_time.microsecond:
            raise ValueError('Reminder time must be a local HH:MM time')
        return self


class Command(Input):
    request_id: UUID


class TimedCommand(Command):
    starts_at: datetime
    ends_at: datetime

    @field_validator('starts_at','ends_at')
    @classmethod
    def wire_precision(cls, value):
        # Django's JSON encoder emits milliseconds. Store that same precision so
        # booking at a returned ends_at never produces a sub-millisecond overlap.
        return value.replace(microsecond=value.microsecond//1000*1000)


class Schedule(TimedCommand):
    round: int = Field(ge=1, le=6)
    panel_ids: list[UUID] = Field(min_length=1, max_length=2)
    feedback_needed: StrictBool = True


class Reschedule(TimedCommand):
    # Left out, the same people interview.
    panel_ids: list[UUID] | None = Field(None, min_length=1, max_length=2)
    feedback_needed: StrictBool | None = None  # Left out, it stays as it was booked.
    reason: Text
    expected_revision: int = Field(ge=1)


class Cancel(Command):
    reason: Text
    expected_revision: int = Field(ge=1)


class Answer(Input):
    question_id: UUID
    value: StrictBool | StrictInt | Text


class Submission(Command):
    answers: list[Answer] = Field(max_length=50)
    note: Text
    result: Literal['cleared', 'rejected', 'clarified']
    confidential: StrictBool = False


class Confidential(Input):
    confidential: StrictBool


class Reason(Command):
    reason: Text


class SkipDecision(Reason):
    approve: StrictBool


class AccessDecision(Input):
    manager_id: UUID
    status: Literal['granted', 'declined', 'withdrawn']


class ExtraQuestion(Command):
    question: Question


class ExtraAnswer(Command):
    value: StrictBool | StrictInt | Text


class Confirmation(Command):
    took_place: StrictBool
    reason: Text | None = None


class Identifier(Schema):
    id: UUID


class ConfiguredRound(Schema):
    position: int
    name: str
    questions: list[Question]


class JobRound(ConfiguredRound):
    own: bool  # False while the job uses the standard form for this round.


class ConfigurationOut(Schema):
    rounds: list[ConfiguredRound]
    reminder_time: time


class ChangeOut(Schema):
    id: int
    interview_id: UUID
    actor_id: UUID
    action: str
    reason: str | None
    old_starts_at: datetime | None
    old_ends_at: datetime | None
    starts_at: datetime
    ends_at: datetime
    revision: int
    changed_at: datetime


class InterviewEmailOut(Schema):
    id: UUID
    kind: Literal['scheduled','rescheduled','cancelled']
    recipient: str
    status: Literal['queued','sent','failed']
    error: str | None
    created_at: datetime
    sent_at: datetime | None
    can_resend: bool


class InterviewOut(Schema):
    id: UUID
    application_id: UUID
    round: int
    round_name: str
    status: Literal['scheduled','cancelled']
    starts_at: datetime
    ends_at: datetime
    provider: Literal['google_meet','zoom','in_person']
    reschedule_reason: str | None
    scheduled_by: UUID
    meeting_link: str | None
    form_snapshot: list[Question]
    feedback_required: bool
    took_place: bool | None
    revision: int
    integration_status: Literal['pending','synced','failed']
    sync_error: str | None
    panel_ids: list[UUID]
    feedback_complete: bool
    history: list[ChangeOut]
    emails: list[InterviewEmailOut]  # Only for people who see every interview.


class ListedAccess(Schema):
    manager_id: UUID
    status: Literal['pending','granted','declined','withdrawn']


class ListedSkip(Schema):
    id: UUID
    status: Literal['pending','approved','declined','excused']
    reason: str


class ListedRound(Schema):
    """One booked round as lists show it."""
    id: UUID
    application_id: UUID
    round: int
    starts_at: datetime
    ends_at: datetime
    provider: Literal['google_meet','zoom','in_person']
    meeting_link: str | None
    revision: int
    integration_status: Literal['pending','synced','failed']
    panel_ids: list[UUID]
    took_place: bool | None
    feedback_required: bool
    feedback_complete: bool
    form_snapshot: list[Question]  # Empty unless the signed-in person still has to fill it in.
    result: Literal['cleared','rejected','clarified'] | None  # Both are None for feedback this person may not read.
    confidential: bool | None
    skip: ListedSkip | None  # The latest request.
    access: list[ListedAccess]  # Only for people who decide about confidential feedback.


class ExtraOut(Schema):
    id: UUID
    feedback_id: UUID
    question: Question
    requested_by: UUID
    requested_at: datetime
    answered_by: UUID | None
    answer: bool | int | str | None
    answered_at: datetime | None


class FeedbackOut(Schema):
    id: UUID
    interview_id: UUID
    submitted_by: UUID
    answers: list[Answer]
    note: str | None
    result: Literal['cleared','rejected','clarified']
    confidential: bool
    submitted_at: datetime
    questions: list[Question]
    additional_answers: list[ExtraOut]


class SkipOut(Schema):
    id: UUID
    interview_id: UUID
    asked_by: UUID
    reason: str
    status: Literal['pending','approved','declined','excused']
    requested_at: datetime
    decided_by: UUID | None
    decided_at: datetime | None
    decision_reason: str | None


class AccessOut(Identifier):
    status: Literal['pending','granted','declined','withdrawn']


class AccessRecord(AccessOut):
    manager_id: UUID
    requested_at: datetime
    decided_by: UUID | None
    decided_at: datetime | None


class ConfidentialOut(Identifier):
    confidential: bool

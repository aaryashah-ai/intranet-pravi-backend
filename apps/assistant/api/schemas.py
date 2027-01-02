from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from ninja import Schema
from pydantic import Field, StringConstraints, model_validator

from apps.people.api.schemas import Input


class SummaryIn(Input):
    kind: Literal['candidate', 'round', 'rounds', 'prepare']
    application_id: UUID
    round: int | None = Field(None, ge=1, le=6)


class ChatIn(Input):
    """A question, or a summary from a button."""
    message: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] = ''
    summary: SummaryIn | None = None
    conversation_id: UUID | None = None
    application_id: UUID | None = None  # The candidate on the screen. Checked like every other read.

    @model_validator(mode='after')
    def one_of_them(self):
        if bool(self.message) == bool(self.summary):
            raise ValueError('Send a message or a summary')
        return self


class TaskIn(Input):
    task: str = Field(max_length=40)
    details: dict[Annotated[str, Field(max_length=40)], Annotated[str, Field(max_length=2000)]] = Field({}, max_length=12)
    conversation_id: UUID | None = None


class AnswerIn(Input):
    key: str = Field(max_length=40)
    value: Annotated[str, Field(max_length=2000)] | Annotated[list[Annotated[str, Field(max_length=100)]], Field(max_length=5)] | None


class ConfirmIn(Input):
    version: int
    check: str = Field(max_length=64)


class RatingIn(Input):
    helpful: bool | None


class StatusOut(Schema):
    enabled: bool
    left: int  # Questions today.
    free_tier: bool  # The provider may read what is asked, so the panel warns.
    suggestions: list[str]


class OptionOut(Schema):
    value: str
    label: str
    note: str


class QuestionOut(Schema):
    key: str
    label: str
    question: str
    kind: Literal['choice', 'date', 'time', 'text']
    most: int
    skip: str  # The button for choosing nothing. Empty when an answer is needed.
    options: list[OptionOut]
    more: bool  # Searching finds more than these options.


class FilledOut(Schema):
    key: str
    label: str
    value: str
    kind: str


class RowOut(Schema):
    label: str
    value: str


class ConfirmOut(Schema):
    button: str
    danger: bool
    rows: list[RowOut]
    warnings: list[str]
    check: str


class DoneOut(Schema):
    message: str
    href: str
    changed: Literal['leave', 'recruitment']
    application_id: UUID | None


class TaskCardOut(Schema):
    type: Literal['task']
    id: UUID
    task: str
    title: str
    status: Literal['open', 'done', 'cancelled', 'expired']
    version: int
    filled: list[FilledOut]
    question: QuestionOut | None
    confirm: ConfirmOut | None
    note: str
    result: DoneOut | None


class StartedOut(Schema):
    conversation_id: UUID
    card: TaskCardOut


class MessageOut(Schema):
    id: UUID
    role: Literal['user', 'assistant']
    text: str
    cards: list[dict[str, Any]]
    sources: list[dict[str, str]]
    helpful: bool | None


class ConversationOut(Schema):
    id: UUID | None
    messages: list[MessageOut]


class DayOut(Schema):
    day: date
    people: int
    questions: int
    input_tokens: int
    output_tokens: int


class ToolOut(Schema):
    tool: str
    ok: int
    refused: int
    failed: int


class UsageOut(Schema):
    days: list[DayOut]
    tools: list[ToolOut]

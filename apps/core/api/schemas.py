from uuid import UUID
from datetime import datetime

from ninja import Schema


class HealthOut(Schema):
    status: str
    service: str


class CurrentUserOut(Schema):
    id: UUID
    email: str
    name: str
    role: str
    permissions: list[str]
    is_joining: bool  # Sees only the onboarding forms.
    company_domain: str  # A new company address is firstname.lastname at this.


class PendingWorkOut(Schema):
    """A count is null when the person does not do that kind of work."""
    reviews: int | None
    calls: int | None
    callbacks: int | None
    feedback: int | None
    feedback_skips: int | None
    channels_to_post: int | None


class NotificationOut(Schema):
    id: UUID
    kind: str
    title: str
    link: str
    read_at: datetime | None
    created_at: datetime


class NotificationsReadIn(Schema):
    newest_id: UUID


class NotificationsReadOut(Schema):
    read: int


class NotificationReadOut(Schema):
    id: UUID
    read_at: datetime

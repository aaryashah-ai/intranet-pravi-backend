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


class NotificationOut(Schema):
    id: UUID
    kind: str
    title: str
    link: str
    read_at: datetime | None
    created_at: datetime


class NotificationReadOut(Schema):
    id: UUID
    read_at: datetime

from uuid import UUID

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

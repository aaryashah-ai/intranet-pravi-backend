"""Development identity adapter. Production identity is intentionally not implemented here."""

from dataclasses import dataclass
from uuid import UUID

from django.conf import settings

from apps.common.queries.users import get_active_user_with_permissions


@dataclass(frozen=True, slots=True)
class AuthenticatedUser:
    id: UUID
    email: str
    name: str
    role: str
    permissions: frozenset[str]


def authenticate_development_request(request) -> AuthenticatedUser | None:
    """Authenticate a local request by user UUID only when debug auth is explicitly enabled."""
    if not getattr(settings, "DEV_AUTH_ENABLED", False):
        return None

    raw_user_id = request.headers.get("X-Dev-User-ID", "")
    try:
        user_id = UUID(raw_user_id)
    except (AttributeError, TypeError, ValueError):
        return None

    row = get_active_user_with_permissions(user_id)
    if row is None:
        return None

    return AuthenticatedUser(
        id=row["id"],
        email=row["email"],
        name=row["name"],
        role=row["role"],
        permissions=frozenset(row["permissions"]),
    )

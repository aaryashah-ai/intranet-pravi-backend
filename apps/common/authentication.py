"""Server-side Google sessions over the schema's users table."""

from dataclasses import dataclass
from uuid import UUID

from django.conf import settings
from ninja.security import APIKeyCookie

from apps.accounts.queries import identity_matches
from apps.common.queries.users import get_active_user_with_permissions


@dataclass(frozen=True, slots=True)
class AuthenticatedUser:
    id: UUID
    email: str
    name: str
    role: str
    permissions: frozenset[str]


def authenticate_session(request) -> AuthenticatedUser | None:
    raw_user_id = request.session.get("user_id", "")
    try:
        user_id = UUID(raw_user_id)
    except (AttributeError, TypeError, ValueError):
        return None

    row = get_active_user_with_permissions(user_id)
    identity = identity_matches(user_id=user_id, subject=request.session.get("google_subject", ""))
    if (row is None or identity is None
            or identity["hosted_domain"] not in settings.GOOGLE_ALLOWED_DOMAINS
            or row["email"].lower() != request.session.get("authenticated_email")
            or row["email"].rsplit("@", 1)[-1].lower() not in settings.GOOGLE_ALLOWED_DOMAINS):
        request.session.flush()
        return None

    return AuthenticatedUser(
        id=row["id"],
        email=row["email"],
        name=row["name"],
        role=row["role"],
        permissions=frozenset(row["permissions"]),
    )


class GoogleSessionAuth(APIKeyCookie):
    # APIKeyCookie enforces CSRF on unsafe Ninja requests; a plain callable does not.
    param_name = settings.SESSION_COOKIE_NAME

    def authenticate(self, request, key):
        return authenticate_session(request)

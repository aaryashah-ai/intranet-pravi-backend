"""Server-side sessions over the schema's users table."""

import hashlib
import hmac
from dataclasses import dataclass
from uuid import UUID

from django.conf import settings
from ninja.security import APIKeyCookie

from apps.accounts.queries import identity_matches
from apps.common.queries.users import get_active_user_with_permissions


def signed_in_with_staging_code(session) -> bool:
    """Always false in production, where STAGING_LOGIN_CODE cannot be set."""
    if not settings.STAGING_LOGIN_CODE:
        return False
    current = hashlib.sha256(settings.STAGING_LOGIN_CODE.encode()).hexdigest()
    return hmac.compare_digest(session.get("staging_code_hash", ""), current)


def signed_in_with_google(session, user_id) -> bool:
    identity = identity_matches(user_id=user_id, subject=session.get("google_subject", ""))
    return identity is not None and identity["hosted_domain"] in settings.GOOGLE_ALLOWED_DOMAINS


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
    if (row is None
            or not (signed_in_with_google(request.session, user_id) or signed_in_with_staging_code(request.session))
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

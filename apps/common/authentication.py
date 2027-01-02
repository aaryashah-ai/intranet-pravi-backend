"""Server-side sessions over the schema's users table."""

import hashlib
import hmac
from dataclasses import dataclass
from uuid import UUID

from django.conf import settings
from ninja.errors import HttpError
from ninja.security import APIKeyCookie

from apps.accounts.queries import find_microsoft_identity, identity_matches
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


def signed_in_with_microsoft(session, user_id) -> bool:
    subject = session.get("microsoft_subject")
    if not subject or not settings.MICROSOFT_TENANT_ID:
        return False
    identity = find_microsoft_identity(user_id=user_id)
    return (identity is not None and identity["subject"] == subject
            and identity["tenant_id"] == settings.MICROSOFT_TENANT_ID)


@dataclass(frozen=True, slots=True)
class AuthenticatedUser:
    id: UUID
    email: str
    name: str
    role: str
    permissions: frozenset[str]
    joining_id: UUID | None = None  # A new joiner whose forms HR has not verified yet.


def authenticate_session(request) -> AuthenticatedUser | None:
    raw_user_id = request.session.get("user_id", "")
    try:
        user_id = UUID(raw_user_id)
    except (AttributeError, TypeError, ValueError):
        return None

    row = get_active_user_with_permissions(user_id)
    if (row is None
            or not (signed_in_with_google(request.session, user_id)
                    or signed_in_with_microsoft(request.session, user_id)
                    or signed_in_with_staging_code(request.session))
            or row["email"].lower() != request.session.get("authenticated_email")
            or row["email"].rsplit("@", 1)[-1].lower() not in settings.GOOGLE_ALLOWED_DOMAINS):
        request.session.flush()
        return None

    return AuthenticatedUser(
        id=row["id"],
        email=row["email"],
        name=row["name"],
        role=row["role"],
        permissions=frozenset() if row["joining_id"] else frozenset(row["permissions"]),
        joining_id=row["joining_id"],
    )


class AnySessionAuth(APIKeyCookie):
    """Everybody who signed in, new joiners too. Only for what both need."""
    # APIKeyCookie enforces CSRF on unsafe Ninja requests; a plain callable does not.
    param_name = settings.SESSION_COOKIE_NAME

    def authenticate(self, request, key):
        return authenticate_session(request)


class GoogleSessionAuth(AnySessionAuth):
    """The normal case. Until HR has verified them, new joiners get nothing from here."""

    def authenticate(self, request, key):
        user = authenticate_session(request)
        if user is not None and user.joining_id:
            raise HttpError(403, "The intranet opens after HR has verified your onboarding forms")
        return user


class JoinerAuth(AnySessionAuth):
    """The forms of a new joiner, only for that person."""

    def authenticate(self, request, key):
        user = authenticate_session(request)
        if user is not None and not user.joining_id:
            raise HttpError(403, "You have no open onboarding forms")
        return user

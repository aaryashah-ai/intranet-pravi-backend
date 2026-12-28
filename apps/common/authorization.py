"""Reusable permission checks for API routes and business services."""

from ninja.errors import HttpError

from apps.common.authentication import AuthenticatedUser


def has_permission(user: AuthenticatedUser, permission_key: str) -> bool:
    return permission_key in user.permissions


def require_permission(user: AuthenticatedUser, permission_key: str) -> None:
    if not has_permission(user, permission_key):
        raise HttpError(403, "Permission denied")

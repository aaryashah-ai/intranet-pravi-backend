"""Refresh mutation privileges after acquiring the shared account/workflow write lock."""
from ninja.errors import HttpError
from apps.common.authentication import AuthenticatedUser
from apps.common.queries.users import get_active_user_with_permissions


def current_actor(actor):
    row = get_active_user_with_permissions(actor.id)
    if row is None or row['joining_id']:
        raise HttpError(403, 'Account is no longer active')
    return AuthenticatedUser(row['id'], row['email'], row['name'], row['role'], frozenset(row['permissions']))

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from ninja.errors import HttpError

from apps.common.authorization import require_permission
from apps.common.services.accounts import (
    create_account, deactivate_account, require_account_manager, set_user_permission,
)
from apps.people.queries import users
from .common import audit_change, found, nonnull, write_transaction
from .employees import create_employee


def detail(actor, user_id):
    require_permission(actor, "people.manage")
    row = found(users.get_user(user_id), "User")
    return {**row, "permissions": users.get_permissions(user_id)}


def apply_permissions(actor, user_id, changes):
    # Respect calls.log -> pay.view regardless of JSON object key order.
    ordered = sorted(changes, key=lambda key: (
        0 if key == "calls.log" and not changes[key] else
        1 if key == "pay.view" and changes[key] else
        3 if key == "pay.view" and not changes[key] else 2, key,
    ))
    for key in ordered:
        set_user_permission(actor, target_user_id=user_id, permission_key=key, enabled=changes[key])


@write_transaction
def create_person(actor, *, email, name, role, permissions, employee=None):
    require_account_manager(actor, role)
    email = email.strip().lower()
    try:
        validate_email(email)
    except ValidationError as exc:
        raise HttpError(400, "A valid company email is required") from exc
    if not settings.GOOGLE_ALLOWED_DOMAINS:
        raise HttpError(503, "Configure the company domain before adding accounts")
    if (email.rsplit("@", 1)[-1] not in settings.GOOGLE_ALLOWED_DOMAINS
            or email.rsplit("@", 1)[-1] in {"gmail.com", "googlemail.com"}):
        raise HttpError(400, "Use an allowed company email domain")
    user_id = create_account(actor, email=email, name=name, role=role)
    apply_permissions(actor, user_id, permissions)
    if employee is not None:
        create_employee(actor, user_id=user_id, values=employee)
    return detail(actor, user_id)


@write_transaction
def patch_user(actor, user_id, changes):
    require_permission(actor, "people.manage")
    old = found(users.get_user(user_id), "User")
    require_account_manager(actor, old["role"])
    nonnull(changes, ("name", "role", "permissions"))
    new = {**old, **{key: value for key, value in changes.items() if key in {"name", "role"}}}
    require_account_manager(actor, new["role"])
    if new["role"] != old["role"]:
        if user_id == actor.id:
            raise HttpError(403, "You cannot change your own role")
        if old["role"] == "super_admin" and old["is_active"] and users.active_super_admin_count() <= 1:
            raise HttpError(409, "At least one active super admin must remain")
    permission_changes = dict(changes.get("permissions", {}))
    if new["role"] != "hr" and "calls.log" in users.get_permissions(user_id):
        set_user_permission(actor, target_user_id=user_id, permission_key="calls.log", enabled=False)
        if permission_changes.get("calls.log") is False:
            permission_changes.pop("calls.log")
    users.update(user_id, name=new["name"], role=new["role"])
    apply_permissions(actor, user_id, permission_changes)
    audit_change(actor, entity="users", entity_id=user_id, old=old, new=new)
    return detail(actor, user_id)


@write_transaction
def patch_permissions(actor, user_id, changes):
    require_permission(actor, "people.manage")
    target = found(users.get_user(user_id), "User")
    require_account_manager(actor, target["role"])
    if actor.id == user_id:
        raise HttpError(403, "You cannot change your own permissions")
    apply_permissions(actor, user_id, changes)
    return detail(actor, user_id)


@write_transaction
def deactivate(actor, user_id):
    require_permission(actor, "people.manage")
    deactivate_account(actor, target_user_id=user_id)
    return detail(actor, user_id)

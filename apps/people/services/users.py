from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from ninja.errors import HttpError

from apps.common.authorization import has_permission, require_permission
from apps.common import permissions as P
from apps.common.services.accounts import (
    apply_role_access, create_account, deactivate_account, require_account_manager, set_user_permissions,
)
from apps.people.queries import roles, users
from . import company_email
from .common import audit_change, found, nonnull, write_transaction
from .employees import create_employee


def detail(actor, user_id):
    require_permission(actor, P.PEOPLE_READ)
    row = found(users.get_user(user_id), "User")
    return {**row, "permissions": users.get_permissions(user_id)}


# What whoever adds somebody fills in about them. The wedding date is the only one that may be left out.
NEEDED_PRIVATE = {"date_of_birth": "date of birth", "blood_group": "blood group", "emergency_contact_name": "emergency contact name",
                  "emergency_contact_relation": "relation with the emergency contact", "emergency_contact_phone": "emergency contact number"}


def apply_permissions(actor, user_id, changes):
    if changes:
        set_user_permissions(actor, target_user_id=user_id, changes=changes)


def check_role(actor, *, role, custom_role_id, old=None):
    """Who may give this role. Created roles are for super admins, or HR could give someone more than HR has."""
    if custom_role_id is not None:
        if role != "employee":
            raise HttpError(400, "A created role is given instead of a built-in one")
        found(roles.get_role(custom_role_id), "Role")
    if actor.role == "super_admin":
        return
    if custom_role_id != (old["custom_role_id"] if old else None):
        raise HttpError(403, "Only a super admin can give or take away a created role")
    if role == "hr" and actor.role == "employee" and (old is None or old["role"] != "hr"):
        # Someone who only manages people could otherwise make an HR account with more access than their own.
        raise HttpError(403, "Only HR, admins and super admins can give the HR role")


@write_transaction
def create_person(actor, *, email, name, role, permissions, employee=None, custom_role_id=None,
                  application_id=None):
    require_account_manager(actor, role, P.PEOPLE_CREATE)
    check_role(actor, role=role, custom_role_id=custom_role_id)
    if application_id is not None and employee is None:
        raise HttpError(400, "A candidate who joined needs an employee record")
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
    if why := company_email.problem(email):
        raise HttpError(400, why)
    # Somebody without the right to write private details could not add anybody if they were asked for.
    if employee is not None and has_permission(actor, P.PERSONAL_UPDATE):
        if missing := [label for field, label in NEEDED_PRIVATE.items() if not employee.get(field)]:
            raise HttpError(400, f"Add the {', '.join(missing)}")
    user_id = create_account(actor, email=email, name=name, role=role, custom_role_id=custom_role_id)
    apply_permissions(actor, user_id, permissions)
    if employee is not None:
        create_employee(actor, user_id=user_id, values=employee, application_id=application_id)
    return detail(actor, user_id)


@write_transaction
def patch_user(actor, user_id, changes):
    old = found(users.get_user(user_id), "User")
    changing_role = any(field in changes for field in ("role", "custom_role_id"))
    require_account_manager(actor, old["role"], P.ROLES_UPDATE if changing_role else P.PEOPLE_UPDATE)
    if "name" in changes:
        require_permission(actor, P.PEOPLE_UPDATE)
    nonnull(changes, ("name", "role", "permissions"))
    new = {**old, **{key: value for key, value in changes.items() if key in {"name", "role", "custom_role_id"}}}
    if new["role"] != "employee" and "custom_role_id" not in changes:
        new["custom_role_id"] = None  # Another built-in role replaces the created one.
    require_account_manager(actor, new["role"], P.ROLES_UPDATE if changing_role else P.PEOPLE_UPDATE)
    check_role(actor, role=new["role"], custom_role_id=new["custom_role_id"], old=old)
    if (new["role"], new["custom_role_id"]) != (old["role"], old["custom_role_id"]):
        if user_id == actor.id:
            raise HttpError(403, "You cannot change your own role")
        if old["role"] == "super_admin" and old["is_active"] and users.active_super_admin_count() <= 1:
            raise HttpError(409, "At least one active super admin must remain")
    users.update(user_id, name=new["name"], role=new["role"], custom_role_id=new["custom_role_id"])
    if ("role" in changes or "custom_role_id" in changes) and user_id != actor.id:
        apply_role_access(actor, target_user_id=user_id, role=new["role"], previous_role=old["role"],
                          custom_role_id=new["custom_role_id"], previous_custom_role_id=old["custom_role_id"])
    apply_permissions(actor, user_id, changes.get("permissions", {}))
    audit_change(actor, entity="users", entity_id=user_id, old=old, new=new)
    return detail(actor, user_id)


@write_transaction
def patch_permissions(actor, user_id, changes):
    require_permission(actor, P.PEOPLE_UPDATE)
    target = found(users.get_user(user_id), "User")
    require_account_manager(actor, target["role"])
    if actor.id == user_id:
        raise HttpError(403, "You cannot change your own permissions")
    apply_permissions(actor, user_id, changes)
    return detail(actor, user_id)


@write_transaction
def deactivate(actor, user_id):
    require_permission(actor, P.PEOPLE_DELETE)
    deactivate_account(actor, target_user_id=user_id)
    return detail(actor, user_id)

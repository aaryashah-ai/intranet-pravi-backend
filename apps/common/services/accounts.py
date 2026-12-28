"""Account provisioning and per-user permission mutations using raw SQL."""

import json
from uuid import UUID

from django.db import transaction
from ninja.errors import HttpError

from apps.common.authentication import AuthenticatedUser
from apps.common.authorization import has_permission
from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.db.locks import lock_people_graph
from apps.common.services.audit import record_event

ASSIGNABLE_ROLES = frozenset({"employee", "hr", "admin", "super_admin"})


def require_account_manager(actor: AuthenticatedUser, target_role: str | None = None) -> None:
    if not has_permission(actor, "people.manage"):
        raise HttpError(403, "Permission denied")
    if actor.role == "super_admin":
        return
    if target_role not in {"admin", "super_admin"}:
        return
    raise HttpError(403, "Permission denied")


@transaction.atomic
def create_account(actor: AuthenticatedUser, *, email: str, name: str, role: str) -> UUID:
    """Create an account and grant permissions whose default_roles include its role."""
    if role not in ASSIGNABLE_ROLES:
        raise HttpError(400, "Invalid role")
    require_account_manager(actor, role)
    lock_people_graph()

    normalized_email = email.strip().lower()
    normalized_name = name.strip()
    if not normalized_email or not normalized_name:
        raise HttpError(400, "Email and name are required")

    row = fetch_one(
        """
        INSERT INTO users (email, name, role)
        VALUES (%s, %s, %s)
        RETURNING id
        """,
        (normalized_email, normalized_name, role),
    )
    user_id = row["id"]

    execute(
        """
        INSERT INTO user_permissions (user_id, permission_id, granted_by)
        SELECT %s, p.id, %s
        FROM permissions AS p
        WHERE p.default_roles ? %s
        """,
        (user_id, actor.id, role),
    )
    granted = fetch_all(
        """SELECT p.key FROM user_permissions up
        JOIN permissions p ON p.id = up.permission_id WHERE up.user_id = %s""",
        (user_id,),
    )
    record_event(actor_id=actor.id, action="account.created", entity="users",
                 entity_id=user_id, old_value={}, new_value={"role": role, "is_active": True})
    for permission in granted:
        record_event(actor_id=actor.id, action="permission.granted", entity="users",
                     entity_id=user_id, old_value={"permission": permission["key"], "enabled": False},
                     new_value={"permission": permission["key"], "enabled": True})
    return user_id


@transaction.atomic
def set_user_permission(
    actor: AuthenticatedUser,
    *,
    target_user_id: UUID,
    permission_key: str,
    enabled: bool,
) -> None:
    """Grant or revoke one permission while enforcing actor and target limits."""
    if actor.id == target_user_id:
        raise HttpError(403, "You cannot change your own permissions")
    lock_people_graph()

    target = fetch_one(
        "SELECT id, role FROM users WHERE id = %s FOR UPDATE",
        (target_user_id,),
    )
    if target is None:
        raise HttpError(404, "User not found")
    require_account_manager(actor, target["role"])

    permission = fetch_one(
        "SELECT id, default_roles FROM permissions WHERE key = %s",
        (permission_key,),
    )
    if permission is None:
        raise HttpError(404, "Permission not found")
    if enabled and permission_key == "calls.log" and target["role"] != "hr":
        raise HttpError(400, "The calls.log permission is only available to HR accounts")
    default_roles = permission["default_roles"]
    if isinstance(default_roles, str):
        default_roles = json.loads(default_roles)
    if (actor.role != "super_admin" and not has_permission(actor, permission_key)
            and target["role"] not in default_roles):
        raise HttpError(403, "You cannot grant or revoke a permission you do not hold")

    target_permissions = {
        row["key"] for row in fetch_all(
            """SELECT p.key FROM user_permissions up
            JOIN permissions p ON p.id = up.permission_id WHERE up.user_id = %s""",
            (target_user_id,),
        )
    }
    if enabled and permission_key == "calls.log" and "pay.view" not in target_permissions:
        raise HttpError(400, "Grant pay.view before calls.log")
    if not enabled and permission_key == "pay.view" and "calls.log" in target_permissions:
        raise HttpError(400, "Revoke calls.log before pay.view")

    if enabled:
        changed = execute(
            """
            INSERT INTO user_permissions (user_id, permission_id, granted_by)
            VALUES (%s, %s, %s)
            ON CONFLICT (user_id, permission_id) DO NOTHING
            """,
            (target_user_id, permission["id"], actor.id),
        )
    else:
        changed = execute(
            "DELETE FROM user_permissions WHERE user_id = %s AND permission_id = %s",
            (target_user_id, permission["id"]),
        )
    if changed:
        record_event(actor_id=actor.id,
                     action="permission.granted" if enabled else "permission.revoked",
                     entity="users", entity_id=target_user_id,
                     old_value={"permission": permission_key, "enabled": not enabled},
                     new_value={"permission": permission_key, "enabled": enabled})


@transaction.atomic
def deactivate_account(actor: AuthenticatedUser, *, target_user_id: UUID) -> bool:
    """Deactivate an account without permitting self-deactivation or removing the last super admin."""
    if actor.id == target_user_id:
        raise HttpError(403, "You cannot deactivate your own account")
    lock_people_graph()

    # Lock active super-admin rows in a stable order so concurrent deactivations cannot
    # both observe the same count and leave the organization without an active super admin.
    active_super_admins = fetch_all(
        """
        SELECT id
        FROM users
        WHERE role = 'super_admin' AND is_active = TRUE
        ORDER BY id
        FOR UPDATE
        """
    )
    target = fetch_one(
        "SELECT id, role, is_active FROM users WHERE id = %s FOR UPDATE",
        (target_user_id,),
    )
    if target is None:
        raise HttpError(404, "User not found")
    require_account_manager(actor, target["role"])
    if not target["is_active"]:
        return False
    if target["role"] == "super_admin" and len(active_super_admins) <= 1:
        raise HttpError(409, "At least one active super admin must remain")

    execute("UPDATE users SET is_active = FALSE WHERE id = %s", (target_user_id,))
    record_event(actor_id=actor.id, action="account.deactivated", entity="users",
                 entity_id=target_user_id, old_value={"is_active": True},
                 new_value={"is_active": False})
    return True

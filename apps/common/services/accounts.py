"""Account provisioning, role access and additional access using raw SQL."""

from uuid import UUID

from ninja.errors import HttpError

from apps.common.authentication import AuthenticatedUser
from apps.common.authorization import has_permission
from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.db.locks import lock_people_graph
from apps.common.services.audit import audited_transaction, record_event

ASSIGNABLE_ROLES = frozenset({"employee", "hr", "admin", "super_admin"})
# Access that is of no use, or misleading, without the other one.
NEEDS = {"calls.log": "pay.view", "leave.approve": "leave.requests", "leave.types": "leave.manage"}


def require_account_manager(actor: AuthenticatedUser, target_role: str | None = None) -> None:
    if not has_permission(actor, "people.manage"):
        raise HttpError(403, "Permission denied")
    if actor.role == "super_admin":
        return
    if target_role not in {"admin", "super_admin"}:
        return
    raise HttpError(403, "Permission denied")


def _held(user_id: UUID) -> set[str]:
    return {row["key"] for row in fetch_all(
        """SELECT p.key FROM user_permissions up
        JOIN permissions p ON p.id = up.permission_id WHERE up.user_id = %s""", (user_id,))}


def _comes_with(role: str | None, custom_role_id: UUID | None = None) -> set[str]:
    if custom_role_id is not None:
        return {row["key"] for row in fetch_all(
            "SELECT p.key FROM role_permissions rp JOIN permissions p ON p.id = rp.permission_id WHERE rp.role_id = %s",
            (custom_role_id,))}
    return {row["key"] for row in fetch_all("SELECT key FROM permissions WHERE default_roles ? %s", (role,))}


def _switch(actor: AuthenticatedUser, user_id: UUID, key: str, enabled: bool) -> None:
    """Store one permission change and its audit record. Callers check who may do this."""
    if enabled:
        changed = execute(
            """INSERT INTO user_permissions (user_id, permission_id, granted_by)
            SELECT %s, id, %s FROM permissions WHERE key = %s
            ON CONFLICT (user_id, permission_id) DO NOTHING""", (user_id, actor.id, key))
    else:
        changed = execute(
            """DELETE FROM user_permissions WHERE user_id = %s
            AND permission_id = (SELECT id FROM permissions WHERE key = %s)""", (user_id, key))
    if changed:
        record_event(actor_id=actor.id, action="permission.granted" if enabled else "permission.revoked",
                     entity="users", entity_id=user_id,
                     old_value={"permission": key, "enabled": not enabled},
                     new_value={"permission": key, "enabled": enabled})


@audited_transaction
def apply_role_access(actor: AuthenticatedUser, *, target_user_id: UUID, role: str,
                      previous_role: str | None = None, custom_role_id: UUID | None = None,
                      previous_custom_role_id: UUID | None = None) -> None:
    """Give everything the role comes with and take away what only the previous role gave.

    Additional access from a super admin stays, apart from calls.log, which only HR may hold.
    """
    require_account_manager(actor, role)
    change_role_access(actor, target_user_id, before=_comes_with(previous_role, previous_custom_role_id),
                       after=_comes_with(role, custom_role_id), may_log_calls=role == "hr")


def change_role_access(actor: AuthenticatedUser, target_user_id: UUID, *, before: set[str], after: set[str],
                       may_log_calls: bool = False) -> None:
    """Move someone from what their role gave to what it gives now. Callers check who may do this."""
    held, wanted = _held(target_user_id), set(after)
    lost = before - wanted
    if not may_log_calls:
        lost.add("calls.log")
    # Additional access may need something that only the old role gave.
    lost |= {key for key, needed in NEEDS.items() if needed in lost and key not in wanted}
    for key in sorted(held & lost):
        _switch(actor, target_user_id, key, False)
    for key in sorted(wanted - held):
        _switch(actor, target_user_id, key, True)


@audited_transaction
def create_account(actor: AuthenticatedUser, *, email: str, name: str, role: str,
                   custom_role_id: UUID | None = None) -> UUID:
    """Create an account with the access its role comes with."""
    if role not in ASSIGNABLE_ROLES:
        raise HttpError(400, "Invalid role")
    require_account_manager(actor, role)
    lock_people_graph()

    normalized_email = email.strip().lower()
    normalized_name = name.strip()
    if not normalized_email or not normalized_name:
        raise HttpError(400, "Email and name are required")

    created = {"role": role, "is_active": True}
    if custom_role_id is not None:
        created["custom_role_id"] = str(custom_role_id)
    row = fetch_one(
        """
        INSERT INTO users (email, name, role, custom_role_id)
        VALUES (%s, %s, %s, %s)
        RETURNING id
        """,
        (normalized_email, normalized_name, role, custom_role_id),
    )
    user_id = row["id"]
    record_event(actor_id=actor.id, action="account.created", entity="users",
                 entity_id=user_id, old_value={}, new_value=created)
    apply_role_access(actor, target_user_id=user_id, role=role, custom_role_id=custom_role_id)
    return user_id


@audited_transaction
def set_user_permission(
    actor: AuthenticatedUser,
    *,
    target_user_id: UUID,
    permission_key: str,
    enabled: bool,
) -> None:
    """Give or remove additional access, on top of what the role comes with. Only super admins may."""
    if actor.id == target_user_id:
        raise HttpError(403, "You cannot change your own permissions")
    lock_people_graph()

    target = fetch_one(
        "SELECT id, role, custom_role_id FROM users WHERE id = %s FOR UPDATE",
        (target_user_id,),
    )
    if target is None:
        raise HttpError(404, "User not found")
    require_account_manager(actor, target["role"])
    if actor.role != "super_admin":
        raise HttpError(403, "Only a super admin can change additional access")

    if fetch_one("SELECT 1 AS found FROM permissions WHERE key = %s", (permission_key,)) is None:
        raise HttpError(404, "Permission not found")
    if not enabled and permission_key in _comes_with(target["role"], target["custom_role_id"]):
        raise HttpError(400, "This access comes with the role. Change the role to remove it")
    if enabled and permission_key == "calls.log" and target["role"] != "hr":
        raise HttpError(400, "The calls.log permission is only available to HR accounts")
    held = _held(target_user_id)
    if enabled and permission_key in NEEDS and NEEDS[permission_key] not in held:
        raise HttpError(400, f"Grant {NEEDS[permission_key]} before {permission_key}")
    needed_by = {key for key, needed in NEEDS.items() if needed == permission_key and key in held}
    if not enabled and needed_by:
        raise HttpError(400, f"Remove {', '.join(sorted(needed_by))} before {permission_key}")
    _switch(actor, target_user_id, permission_key, enabled)


@audited_transaction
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

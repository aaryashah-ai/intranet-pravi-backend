"""What each role gives. Super admins create roles, whose people otherwise count as employees, and change built-in ones."""
from ninja.errors import HttpError

from apps.common import permissions as P
from apps.common.services.accounts import change_role_access, needs
from apps.common.services.actors import current_actor
from apps.common.services.audit import record_event
from apps.people.queries import roles as queries
from .common import found, nonnull, write_transaction

BUILT_IN = {"employee", "hr", "admin", "super admin", "manager"}
def require_super_admin(actor):
    if current_actor(actor).role != "super_admin":
        raise HttpError(403, "Only a super admin can change roles")


def _check(values):
    if values["name"].lower() in BUILT_IN:
        raise HttpError(409, "This is the name of a built-in role. Choose another one")
    return _check_permissions(values["permissions"])


def _check_permissions(permissions, *, may_log_calls=False):
    """The permissions as they are stored. An old one stands for all its parts."""
    if unknown := set(permissions) - queries.known_permissions():
        raise HttpError(404, f"Permission not found: {', '.join(sorted(unknown))}")
    keys = P.split(permissions)
    if "onboarding.manage" in permissions and P.PEOPLE_CREATE not in keys:
        keys -= P.ONLY_WITH_PEOPLE_CREATE
    if P.CALLS_CREATE in keys and not may_log_calls:
        raise HttpError(400, "Only HR can log screening calls")
    required = needs()
    for key in sorted(keys):
        if missing := required[key] - keys:
            raise HttpError(400, f"{key} also needs {', '.join(sorted(missing))}")
    return P.with_old(keys)


def _record(actor, action, role_id, old, new):
    def kept(role):
        return {field: role[field] for field in ("name", "permissions")} if role else {}
    record_event(actor_id=actor.id, action=f"role.{action}", entity="roles", entity_id=role_id,
                 old_value=kept(old), new_value=kept(new))


@write_transaction
def create_role(actor, *, name, description, permissions):
    require_super_admin(actor)
    permissions = _check({"name": name, "permissions": permissions})
    role_id = queries.create(name=name, description=description, created_by=actor.id)
    queries.set_permissions(role_id, permissions)
    role = queries.get_role(role_id)
    _record(actor, "created", role_id, None, role)
    return role


@write_transaction
def patch_role(actor, role_id, changes):
    """Changes everyone who has the role. Additional access given to one person stays."""
    require_super_admin(actor)
    nonnull(changes, ("name", "description", "permissions"))
    old = found(queries.get_role(role_id), "Role")
    new = {**old, **changes}
    new["permissions"] = _check(new)
    queries.update(role_id, name=new["name"], description=new["description"])
    queries.set_permissions(role_id, new["permissions"])
    for user_id in queries.list_holders(role_id):
        change_role_access(actor, user_id, before=set(old["permissions"]), after=set(new["permissions"]))
    role = queries.get_role(role_id)
    if role != old:
        _record(actor, "updated", role_id, old, role)
    return role


@write_transaction
def patch_built_in_role(actor, role, permissions):
    """Changes everyone with this built-in role. Its name stays, because many rules depend on it."""
    require_super_admin(actor)
    if role == "super_admin":
        # Otherwise one mistake could leave nobody who can repair it.
        raise HttpError(400, "Super admins always have full access")
    after = _check_permissions(permissions, may_log_calls=role == "hr")
    before = queries.built_in_permissions(role)
    queries.set_built_in_permissions(role, after)
    for user_id in queries.list_built_in_holders(role):
        change_role_access(actor, user_id, before=before, after=after, may_log_calls=role == "hr")
    if before != after:
        _record(actor, "updated", role, {"name": role, "permissions": sorted(before)},
                {"name": role, "permissions": sorted(after)})
    return {"role": role, "permissions": sorted(after)}


@write_transaction
def delete_role(actor, role_id):
    require_super_admin(actor)
    old = found(queries.get_role(role_id), "Role")
    if old["people"]:
        raise HttpError(409, "People still have this role. Give them another one first")
    queries.delete(role_id)
    _record(actor, "deleted", role_id, old, None)

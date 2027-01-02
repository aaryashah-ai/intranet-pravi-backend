from ninja.errors import HttpError

from apps.common import permissions as P
from apps.common.authorization import require_permission
from apps.hrms.services.reassignment import reassign_pending_requests
from apps.people.queries import employees, organization
from .common import audit_change, found, nonnull, today, write_transaction


def require_active_employee(employee_id):
    if employee_id is not None and employees.active_employee(employee_id, today()) is None:
        raise HttpError(400, "Choose an active employee")


def require_team_manager(employee_id):
    """Every team has a manager, under a super admin and above everyone else."""
    if employee_id is None:
        raise HttpError(400, "Choose a manager for this team")
    require_active_employee(employee_id)
    if employees.get_role(employee_id) == "super_admin":
        raise HttpError(400, "A super admin is already above every team. Choose someone else as its manager")


def require_active_department(department_id):
    department = found(organization.get_department(department_id), "Department")
    if not department["is_active"]:
        raise HttpError(400, "Choose an active department")
    return department


def require_change(actor, changes, old):
    """Retiring and bringing back is removing. Everything else is changing."""
    retiring = "is_active" in changes and changes["is_active"] != old["is_active"]
    if retiring:
        require_permission(actor, P.DEPARTMENTS_DELETE)
    if not retiring or any(key != "is_active" and value != old.get(key) for key, value in changes.items()):
        require_permission(actor, P.DEPARTMENTS_UPDATE)


@write_transaction
def create_department(actor, values):
    require_permission(actor, P.DEPARTMENTS_CREATE)
    require_active_employee(values.get("head_id"))
    department_id = organization.create_department(values)
    result = organization.get_department(department_id)
    audit_change(actor, entity="departments", entity_id=department_id, old={}, new=result)
    return result


@write_transaction
def patch_department(actor, department_id, changes):
    require_permission(actor, P.DEPARTMENTS_READ)
    old = found(organization.get_department(department_id), "Department")
    require_change(actor, changes, old)
    nonnull(changes, ("name", "is_active"))
    if "head_id" in changes and changes["head_id"] != old["head_id"]:
        require_active_employee(changes["head_id"])
    new = {**old, **changes}
    organization.update_department(department_id, new)
    audit_change(actor, entity="departments", entity_id=department_id, old=old, new=new)
    # A department head decides leave for people without a manager.
    if (new["head_id"], new["is_active"]) != (old["head_id"], old["is_active"]):
        reassign_pending_requests(actor_user_id=actor.id)
    return new


def validate_parent(parent_id, department_id):
    if parent_id is not None:
        parent = found(organization.get_team(parent_id), "Parent team")
        if not parent["is_active"] or parent["department_id"] != department_id:
            raise HttpError(400, "Parent team must be active and in the same department")


@write_transaction
def create_team(actor, values):
    require_permission(actor, P.DEPARTMENTS_CREATE)
    require_active_department(values["department_id"])
    validate_parent(values.get("parent_team_id"), values["department_id"])
    require_team_manager(values.get("manager_id"))
    team_id = organization.create_team(values)
    result = organization.get_team(team_id)
    audit_change(actor, entity="teams", entity_id=team_id, old={}, new=result)
    return result


@write_transaction
def patch_team(actor, team_id, changes):
    require_permission(actor, P.DEPARTMENTS_READ)
    old = found(organization.get_team(team_id), "Team")
    require_change(actor, changes, old)
    nonnull(changes, ("name", "department_id", "is_active"))
    new = {**old, **changes}
    descendants = organization.subtree(team_id)
    department_changed = new["department_id"] != old["department_id"]
    parent_changed = new["parent_team_id"] != old["parent_team_id"]
    reactivating = new["is_active"] and not old["is_active"]
    if department_changed or reactivating:
        require_active_department(new["department_id"])
    if parent_changed or department_changed or reactivating:
        if new["parent_team_id"] in {row["id"] for row in descendants}:
            raise HttpError(400, "A team cannot report to itself or one of its child teams")
        validate_parent(new["parent_team_id"], new["department_id"])
    if "manager_id" in changes and new["manager_id"] != old["manager_id"]:
        require_team_manager(new["manager_id"])

    # A department move includes the whole subtree. Retirement includes child teams;
    # reactivation is explicit per team so intentionally retired children stay retired.
    retiring = old["is_active"] and not new["is_active"]
    for child in descendants:
        if child["id"] == team_id:
            continue
        updated = {**child}
        if department_changed:
            updated["department_id"] = new["department_id"]
        if retiring:
            updated["is_active"] = False
        if updated != child:
            organization.update_team(child["id"], updated)
            audit_change(actor, entity="teams", entity_id=child["id"], old=child, new=updated)
    organization.update_team(team_id, new)
    audit_change(actor, entity="teams", entity_id=team_id, old=old, new=new)
    if department_changed or new["is_active"] != old["is_active"]:
        reassign_pending_requests(actor_user_id=actor.id)
    return new

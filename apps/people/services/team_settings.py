"""Who sees whose leave, and leave numbers: company values that each team can replace."""
from ninja.errors import HttpError

from apps.common.authorization import has_permission
from apps.common.services.actors import current_actor
from apps.common.services.audit import record_event
from apps.hrms.queries.employees import get_employee_by_user_id
from apps.people.queries import organization, team_settings as queries
from .common import found, nonnull, write_transaction


def require_super_admin(actor):
    # Read again under the write lock, so a role removed a moment ago no longer counts.
    if current_actor(actor).role != "super_admin":
        raise HttpError(403, "Only a super admin can change these settings")


def record_change(actor, *, entity, entity_id, old, new):
    changed = [field for field in queries.FIELDS if old[field] != new[field]]
    record_event(actor_id=actor.id, action=f"{entity}.updated", entity=entity, entity_id=entity_id,
                 old_value={field: old[field] for field in changed},
                 new_value={field: new[field] for field in changed})


@write_transaction
def patch_company(actor, changes):
    require_super_admin(actor)
    nonnull(changes, queries.FIELDS)
    old = queries.get_company()
    new = {**old, **changes}
    if new != old:
        queries.save_company(new, actor.id)
        record_change(actor, entity="settings", entity_id=old["id"], old=old, new=new)
    return new


def team_view(team):
    own, company = queries.get_team(team["id"]), queries.get_company()
    return {"team_id": team["id"], "team_name": team["name"], **{field: {
        "value": company[field] if own[field] is None else own[field],
        "source": "company" if own[field] is None else "team",
        "company_value": company[field],
    } for field in queries.FIELDS}}


def for_team(actor, team_id):
    team = found(organization.get_team(team_id), "Team")
    if actor.role != "super_admin" and not any(
            has_permission(actor, key) for key in ("leave.manage", "departments.manage")):
        employee = get_employee_by_user_id(actor.id)
        if employee is None or (employee["team_id"] != team_id and employee["id"] != team["manager_id"]):
            raise HttpError(403, "Permission denied")
    return team_view(team)


@write_transaction
def patch_team(actor, team_id, changes):
    require_super_admin(actor)
    team = found(organization.get_team(team_id), "Team")
    old = queries.get_team(team_id)
    new = {**old, **changes}
    if new != old:
        queries.save_team(team_id, new, actor.id)
        record_change(actor, entity="team_settings", entity_id=team_id, old=old, new=new)
    return team_view(team)

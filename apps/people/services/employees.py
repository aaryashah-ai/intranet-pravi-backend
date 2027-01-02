from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from ninja.errors import HttpError

from apps.common import permissions as P
from apps.common.authorization import has_permission, require_permission
from apps.common.phone import WRONG as WRONG_PHONE, indian_mobile
from apps.common.services.accounts import require_account_manager
from apps.hrms.services.reassignment import reassign_pending_requests
from apps.people.queries import employees, organization, users
from .common import audit_change, found, nonnull, today, write_transaction
from .organization import require_active_employee
from .team_tree import top_super_admin


def profile(actor, *, employee_id=None, own=False):
    return found(employees.get_profile(actor_id=actor.id, can_manage=has_permission(actor, P.PEOPLE_READ),
                                      super_admin=actor.role == "super_admin", employee_id=employee_id, own=own),
                 "Employee") if own else hide_private(actor, found(employees.get_profile(
        actor_id=actor.id, can_manage=has_permission(actor, P.PEOPLE_READ), super_admin=actor.role == "super_admin",
        employee_id=employee_id, own=own), "Employee"))


def hide_private(actor, record):
    """Without "See private details" they are left out, and the answer says so, so that no form saves the emptiness."""
    if record["user_id"] == actor.id or has_permission(actor, P.PERSONAL_READ):
        return record
    return {**record, **{field: None for field in employees.PERSONAL_FIELDS}, "private_hidden": True}


def require_for_changes(actor, changes, old):
    """The last working day ends somebody's access, and private details have a permission of their own."""
    changed = {key for key, value in changes.items() if value != old.get(key)}
    if "left_on" in changed:
        require_permission(actor, P.PEOPLE_DELETE)
    if changed & set(employees.PERSONAL_FIELDS):
        require_permission(actor, P.PERSONAL_UPDATE)
    if not changed or changed - {"left_on", *employees.PERSONAL_FIELDS}:
        require_permission(actor, P.PEOPLE_UPDATE)


def check_phones(values, old):
    """A number that is new or changed has to be an Indian mobile number. One that was saved long ago is not asked about."""
    for field in ("phone", "emergency_contact_phone"):
        if values.get(field) and (old is None or old.get(field) != values[field]):
            if (number := indian_mobile(values[field])) is None:
                raise HttpError(400, WRONG_PHONE)
            values[field] = number


def validate(values, *, old=None, employee_id=None):
    nonnull(values, ("job_title", "joined_on", "meeting_provider", "leave_group"))
    if values.get("left_on") is not None and values["left_on"] < values["joined_on"]:
        raise HttpError(400, "left_on must be on or after joined_on")
    if values.get("personal_email") is not None:
        try:
            validate_email(values["personal_email"])
        except ValidationError as exc:
            raise HttpError(400, "A valid personal email is required") from exc
    if values.get("date_of_birth") is not None and values["date_of_birth"] >= today():
        raise HttpError(400, "date_of_birth must be in the past")
    if values.get("wedding_date") is not None:
        if values["wedding_date"] > today():
            raise HttpError(400, "wedding_date cannot be in the future")
        if values.get("date_of_birth") is not None and values["wedding_date"] <= values["date_of_birth"]:
            raise HttpError(400, "wedding_date must be after date_of_birth")
    team_id = values.get("team_id")
    if team_id is not None and (old is None or old["team_id"] != team_id):
        team = found(organization.get_team(team_id), "Team")
        department = found(organization.get_department(team["department_id"]), "Department")
        if not team["is_active"] or not department["is_active"]:
            raise HttpError(400, "Choose an active team in an active department")
    manager_id = values.get("manager_id")
    if manager_id is not None and (old is None or old["manager_id"] != manager_id):
        require_active_employee(manager_id)
        if employee_id is not None and employee_id in {row["id"] for row in employees.reporting_chain(manager_id)}:
            raise HttpError(400, "Reporting relationships cannot contain a loop")


def with_manager(values, *, role, employee_id=None):
    """Someone in a team without a manager of their own reports to the team's, who reports to a super admin."""
    if role == "super_admin" or values.get("team_id") is None or values.get("manager_id") is not None:
        return values
    team = found(organization.get_team(values["team_id"]), "Team")
    manager_id = team["manager_id"]
    if manager_id == employee_id or (manager_id and employees.active_employee(manager_id, today()) is None):
        manager_id = None
    if manager_id is None and (top := top_super_admin()) and top["has_record"]:
        manager_id = top["id"]
    if employee_id is not None and employee_id in {row["id"] for row in employees.reporting_chain(manager_id)}:
        return values
    return {**values, "manager_id": manager_id}


@write_transaction
def create_employee(actor, *, user_id, values, application_id=None, from_joiner=False):
    """from_joiner: the private details are what the new joiner filled in and HR verified."""
    require_permission(actor, P.PEOPLE_CREATE)
    user = found(users.get_user(user_id), "User")
    require_account_manager(actor, user["role"], P.PEOPLE_CREATE)
    if not from_joiner and any(values.get(field) is not None for field in employees.PERSONAL_FIELDS):
        require_permission(actor, P.PERSONAL_UPDATE)
    if not user["is_active"]:
        raise HttpError(400, "Cannot create a record for an inactive account")
    values = with_manager({"meeting_provider": "google_meet", **values}, role=user["role"])
    validate(values)
    if not from_joiner:  # Theirs were checked when they typed them.
        check_phones(values, None)
    if application_id is not None:
        # Knowing that somebody applied is only for people who see candidates.
        require_permission(actor, P.CANDIDATES_READ)
        application = found(employees.lock_joined(application_id), "Application")
        # HR verified the onboarding forms, or the person is here.
        if not (application["joined_at"] or application["is_verified"]):
            raise HttpError(409, "Mark the candidate as joined first")
        if employees.of_application(application_id) is not None:
            raise HttpError(409, "This candidate already has an employee account")
    employee_id = employees.create(user_id, values, application_id)
    result = profile(actor, employee_id=employee_id)
    audit_change(actor, entity="employees", entity_id=employee_id, old={},
                 new={field: result[field] for field in employees.PROFILE_FIELDS})
    return result


@write_transaction
def patch_employee(actor, employee_id, changes):
    require_permission(actor, P.PEOPLE_READ)
    old = found(employees.get_record(employee_id), "Employee")
    if actor.role != "super_admin" and old["role"] in {"admin", "super_admin"}:
        raise HttpError(403, "Permission denied")
    require_for_changes(actor, changes, old)
    if old["user_id"] == actor.id and actor.role != "super_admin" and changes.get("leave_group", old["leave_group"]) != old["leave_group"]:
        raise HttpError(403, "Someone else must change whether the leave policy covers you")
    new = {**old, **changes}
    if "team_id" in changes or "manager_id" in changes:
        new = with_manager(new, role=old["role"], employee_id=employee_id)
    validate(new, old=old, employee_id=employee_id)
    check_phones(new, old)
    employees.update(employee_id, new)
    audit_change(actor, entity="employees", entity_id=employee_id,
                 old={field: old[field] for field in employees.PROFILE_FIELDS},
                 new={field: new[field] for field in employees.PROFILE_FIELDS})
    if (new["manager_id"], new["team_id"]) != (old["manager_id"], old["team_id"]):
        reassign_pending_requests(actor_user_id=actor.id)
    return profile(actor, employee_id=employee_id)


@write_transaction
def patch_own_record(actor, changes):
    """The API schema limits the fields; work details stay with people.manage."""
    record = found(employees.get_by_user(actor.id), "Employee")
    old = employees.get_record(record["id"])
    if not changes:
        return profile(actor, own=True)
    new = {**old, **changes}
    validate(new, old=old, employee_id=record["id"])
    check_phones(new, old)
    employees.update(record["id"], new)
    audit_change(actor, entity="employees", entity_id=record["id"],
                 old={field: old[field] for field in changes}, new={field: new[field] for field in changes})
    return profile(actor, own=True)


def directory(actor, *, permission, limit, offset):
    permission = next(iter(P.split([permission]))) if permission else None
    full_access = any(has_permission(actor, key) for key in (
        P.PEOPLE_READ, P.DEPARTMENTS_READ, P.BALANCES_UPDATE, P.LEAVE_REQUESTS_READ, P.BALANCES_READ))
    # HR picks approvers and may change who takes a booked interview.
    picks_for_candidates = permission is not None and has_permission(actor, P.CANDIDATES_UPDATE)
    if not (full_access or picks_for_candidates):
        if permission == P.REVIEW:
            require_permission(actor, P.ASSIGN_REVIEWS)
        elif permission == P.INTERVIEW:
            if not any(has_permission(actor, key) for key in (P.INTERVIEWS_CREATE, P.INTERVIEWS_UPDATE)):
                raise HttpError(403, "Permission denied")
        else:
            raise HttpError(403, "Choose an authorized assignment list")
    return employees.directory_page(permission=permission, today=today(), limit=limit, offset=offset)

from typing import Literal
from uuid import UUID

from ninja import Query, Router, Status
from ninja.errors import HttpError

from apps.common import permissions as P
from apps.common.authorization import has_permission, require_permission
from apps.people.queries import employees, organization, roles, users
from apps.people.services import employees as employee_services
from apps.people.services import organization as organization_services
from apps.people.services import roles as role_services
from apps.people.services import team_settings as team_settings_services
from apps.people.services import users as user_services
from apps.people.services.common import found, today
from apps.people.services.team_tree import own_teams, team_tree
from .schemas import (
    ColleagueOut, CompanySettingsOut, CompanySettingsPatch, DepartmentCreate, DepartmentOut, DepartmentPatch, EmployeeCreate, EmployeeOut,
    EmployeePatch, MeetingPreference, OwnRecordPatch, OwnTeamOut, Page, PermissionChanges, PermissionOut,
    BuiltInRole, BuiltInRoleOut, Role, RoleCreate, RoleOut, RolePatch, TeamCreate, TeamListOut, TeamOut, TeamPatch,
    TeamSettingsOut, TeamSettingsPatch, TeamTreeOut, UserCreate, UserDetail, UserPatch,
    UserSummary, WorkEmployee,
)


router = Router(tags=["people and organization"])


def require_organization_reader(actor):
    if not any(has_permission(actor, key) for key in (
        P.PEOPLE_READ, P.DEPARTMENTS_READ, P.JOBS_READ, P.CANDIDATES_READ,
        P.ASSIGN_REVIEWS, P.INTERVIEWS_READ, P.BALANCES_READ, P.LEAVE_REQUESTS_READ,
    )):
        raise HttpError(403, "Permission denied")


@router.get("/permissions/", response=list[PermissionOut])
def permission_catalog(request):
    require_permission(request.auth, P.PEOPLE_READ)
    return users.permission_catalog()


@router.get("/users/", response=Page[UserSummary])
def list_users(request, limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
    require_permission(request.auth, P.PEOPLE_READ)
    return users.page(limit=limit, offset=offset)


@router.post("/users/", response={201: UserDetail})
def create_user(request, payload: UserCreate):
    return Status(201, user_services.create_person(request.auth, **payload.model_dump()))


@router.get("/users/{user_id}/", response=UserDetail)
def user_detail(request, user_id: UUID):
    return user_services.detail(request.auth, user_id)


@router.patch("/users/{user_id}/", response=UserDetail)
def update_user(request, user_id: UUID, payload: UserPatch):
    return user_services.patch_user(request.auth, user_id, payload.model_dump(exclude_unset=True))


@router.patch("/users/{user_id}/permissions/", response=UserDetail)
def update_permissions(request, user_id: UUID, payload: PermissionChanges):
    return user_services.patch_permissions(request.auth, user_id, payload.permissions)


@router.post("/users/{user_id}/deactivate/", response=UserDetail)
def deactivate_user(request, user_id: UUID):
    return user_services.deactivate(request.auth, user_id)


@router.get("/roles/", response=list[RoleOut])
def list_roles(request):
    require_permission(request.auth, P.PEOPLE_READ)
    return roles.list_roles()


@router.post("/roles/", response={201: RoleOut})
def create_role(request, payload: RoleCreate):
    return Status(201, role_services.create_role(request.auth, **payload.model_dump()))


@router.patch("/roles/built-in/{role}/", response=BuiltInRoleOut)
def update_built_in_role(request, role: Role, payload: BuiltInRole):
    return role_services.patch_built_in_role(request.auth, role, payload.permissions)


@router.patch("/roles/{role_id}/", response=RoleOut)
def update_role(request, role_id: UUID, payload: RolePatch):
    return role_services.patch_role(request.auth, role_id, payload.model_dump(exclude_unset=True))


@router.delete("/roles/{role_id}/", response={204: None})
def delete_role(request, role_id: UUID):
    role_services.delete_role(request.auth, role_id)
    return Status(204, None)


@router.get("/departments/", response=Page[DepartmentOut])
def list_departments(request, active: bool | None = None,
                     limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
    require_organization_reader(request.auth)
    return organization.department_page(active=active, limit=limit, offset=offset)


@router.post("/departments/", response={201: DepartmentOut})
def create_department(request, payload: DepartmentCreate):
    return Status(201, organization_services.create_department(request.auth, payload.model_dump()))


@router.get("/departments/{department_id}/", response=DepartmentOut)
def department_detail(request, department_id: UUID):
    require_organization_reader(request.auth)
    return found(organization.get_department(department_id), "Department")


@router.patch("/departments/{department_id}/", response=DepartmentOut)
def update_department(request, department_id: UUID, payload: DepartmentPatch):
    return organization_services.patch_department(request.auth, department_id, payload.model_dump(exclude_unset=True))


@router.get("/teams/", response=Page[TeamListOut])
def list_teams(request, department_id: UUID | None = None, active: bool | None = None,
               limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
    require_organization_reader(request.auth)
    return organization.team_page(department_id=department_id, active=active, limit=limit, offset=offset)


@router.post("/teams/", response={201: TeamOut})
def create_team(request, payload: TeamCreate):
    return Status(201, organization_services.create_team(request.auth, payload.model_dump()))


@router.get("/teams/{team_id}/", response=TeamOut)
def team_detail(request, team_id: UUID):
    require_organization_reader(request.auth)
    return found(organization.get_team(team_id), "Team")


@router.get("/teams/{team_id}/tree/", response=TeamTreeOut)
def team_people(request, team_id: UUID):
    return team_tree(request.auth, team_id)


@router.get("/my-teams/", response=list[OwnTeamOut])
def my_teams(request):
    return own_teams(request.auth)


@router.patch("/teams/{team_id}/", response=TeamOut)
def update_team(request, team_id: UUID, payload: TeamPatch):
    return organization_services.patch_team(request.auth, team_id, payload.model_dump(exclude_unset=True))


@router.get("/team-settings/", response=CompanySettingsOut)
def company_settings(request):
    return team_settings_services.company_view()


@router.patch("/team-settings/", response=CompanySettingsOut)
def update_company_settings(request, payload: CompanySettingsPatch):
    return team_settings_services.patch_company(request.auth, payload.model_dump(exclude_unset=True))


@router.get("/teams/{team_id}/settings/", response=TeamSettingsOut)
def team_settings(request, team_id: UUID):
    return team_settings_services.for_team(request.auth, team_id)


@router.patch("/teams/{team_id}/settings/", response=TeamSettingsOut)
def update_team_settings(request, team_id: UUID, payload: TeamSettingsPatch):
    return team_settings_services.patch_team(request.auth, team_id, payload.model_dump(exclude_unset=True))


@router.get("/directory/", response=Page[WorkEmployee])
def directory(request, permission: Literal["reviews.do", "interviews.take", "my_reviews.update",
                                           "my_interview_feedback.create"] | None = None,
              limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
    return employee_services.directory(request.auth, permission=permission, limit=limit, offset=offset)


@router.get("/colleagues/", response=list[ColleagueOut])
def colleagues(request):
    return employees.colleagues(today())


@router.get("/direct-reports/", response=list[WorkEmployee])
def direct_reports(request):
    return employees.direct_reports(request.auth.id, today())


@router.get("/reporting-tree/", response=list[WorkEmployee])
def reporting_tree(request):
    if not any(has_permission(request.auth, key) for key in (P.PEOPLE_READ, P.DEPARTMENTS_READ, P.BALANCES_UPDATE)):
        raise HttpError(403, "Permission denied")
    return employees.reporting_tree()


@router.get("/employees/me/", response=EmployeeOut)
def own_profile(request):
    return employee_services.profile(request.auth, own=True)


@router.patch("/employees/me/", response=EmployeeOut)
def update_own_profile(request, payload: OwnRecordPatch):
    return employee_services.patch_own_record(request.auth, payload.model_dump(exclude_unset=True))


@router.patch("/employees/me/meeting-preference/", response=EmployeeOut)
def own_meeting_preference(request, payload: MeetingPreference):
    return employee_services.patch_own_record(request.auth, payload.model_dump())


@router.get("/employees/", response=Page[EmployeeOut])
def list_employees(request, limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
    require_permission(request.auth, P.PEOPLE_READ)
    page = employees.profile_page(super_admin=request.auth.role == "super_admin",
                                  actor_id=request.auth.id, limit=limit, offset=offset)
    return {**page, "items": [employee_services.hide_private(request.auth, item) for item in page["items"]]}


@router.post("/employees/", response={201: EmployeeOut})
def create_employee(request, payload: EmployeeCreate):
    values = payload.model_dump()
    user_id = values.pop("user_id")
    return Status(201, employee_services.create_employee(request.auth, user_id=user_id, values=values))


@router.get("/employees/{employee_id}/", response=EmployeeOut)
def employee_detail(request, employee_id: UUID):
    return employee_services.profile(request.auth, employee_id=employee_id)


@router.patch("/employees/{employee_id}/", response=EmployeeOut)
def update_employee(request, employee_id: UUID, payload: EmployeePatch):
    return employee_services.patch_employee(request.auth, employee_id, payload.model_dump(exclude_unset=True))

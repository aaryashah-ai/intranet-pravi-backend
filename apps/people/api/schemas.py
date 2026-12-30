from datetime import date
from typing import Annotated, Generic, Literal, TypeVar
from uuid import UUID

from ninja import Schema
from pydantic import ConfigDict, Field, StrictBool, StringConstraints, field_validator

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Email = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=254)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
LongText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]
BloodGroup = Literal["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"]
Role = Literal["employee", "hr", "admin", "super_admin"]
Provider = Literal["google_meet", "zoom", "in_person"]
T = TypeVar("T")


class Input(Schema):
    model_config = ConfigDict(extra="forbid")

    @field_validator('*', mode='before')
    @classmethod
    def reject_null_character(cls, value):
        if isinstance(value, str) and '\x00' in value:
            raise ValueError('Text cannot contain a null character')
        return value


class Page(Schema, Generic[T]):
    items: list[T]
    total: int
    limit: int
    offset: int


class UserSummary(Schema):
    id: UUID
    email: str
    name: str
    role: Role
    is_active: bool


class UserDetail(UserSummary):
    permissions: list[str]


class EmployeeFields(Input):
    job_title: Name
    joined_on: date
    team_id: UUID | None = None
    manager_id: UUID | None = None
    meeting_provider: Provider = "google_meet"
    left_on: date | None = None
    phone: ShortText | None = None
    personal_email: Email | None = None
    date_of_birth: date | None = None
    address: LongText | None = None
    emergency_contact_name: ShortText | None = None
    emergency_contact_phone: ShortText | None = None
    blood_group: BloodGroup | None = None


class UserCreate(Input):
    email: Email
    name: Name
    role: Role
    permissions: dict[str, StrictBool] = Field(default_factory=dict, max_length=100)
    employee: EmployeeFields | None = None


class UserPatch(Input):
    name: Name | None = None
    role: Role | None = None
    permissions: dict[str, StrictBool] | None = Field(default=None, max_length=100)


class PermissionChanges(Input):
    permissions: dict[str, StrictBool] = Field(max_length=100)


class PermissionOut(Schema):
    key: str
    name: str
    description: str
    default_roles: list[Role]


class DepartmentCreate(Input):
    name: Name
    head_id: UUID | None = None


class DepartmentPatch(Input):
    name: Name | None = None
    head_id: UUID | None = None
    is_active: StrictBool | None = None


class DepartmentOut(Schema):
    id: UUID
    name: str
    head_id: UUID | None
    is_active: bool


class TeamCreate(Input):
    name: Name
    department_id: UUID
    parent_team_id: UUID | None = None
    manager_id: UUID | None = None


class TeamPatch(Input):
    name: Name | None = None
    department_id: UUID | None = None
    parent_team_id: UUID | None = None
    manager_id: UUID | None = None
    is_active: StrictBool | None = None


class TeamOut(Schema):
    id: UUID
    name: str
    department_id: UUID
    manager_id: UUID | None
    parent_team_id: UUID | None
    is_active: bool


class TeamListOut(TeamOut):
    selectable: bool


class WorkEmployee(Schema):
    id: UUID
    user_id: UUID
    name: str
    job_title: str
    team_id: UUID | None
    team_name: str | None
    department_id: UUID | None
    department_name: str | None
    manager_id: UUID | None
    meeting_provider: Provider


class EmployeeOut(WorkEmployee):
    role: Role
    joined_on: date
    left_on: date | None
    application_id: UUID | None
    phone: str | None
    personal_email: str | None
    date_of_birth: date | None
    address: str | None
    emergency_contact_name: str | None
    emergency_contact_phone: str | None
    blood_group: BloodGroup | None


class EmployeeCreate(EmployeeFields):
    user_id: UUID


class EmployeePatch(Input):
    job_title: Name | None = None
    joined_on: date | None = None
    team_id: UUID | None = None
    manager_id: UUID | None = None
    meeting_provider: Provider | None = None
    left_on: date | None = None
    phone: ShortText | None = None
    personal_email: Email | None = None
    date_of_birth: date | None = None
    address: LongText | None = None
    emergency_contact_name: ShortText | None = None
    emergency_contact_phone: ShortText | None = None
    blood_group: BloodGroup | None = None


class OwnRecordPatch(Input):
    phone: ShortText | None = None
    personal_email: Email | None = None
    date_of_birth: date | None = None
    address: LongText | None = None
    emergency_contact_name: ShortText | None = None
    emergency_contact_phone: ShortText | None = None
    blood_group: BloodGroup | None = None


class ColleagueOut(Schema):
    id: UUID
    user_id: UUID
    name: str
    job_title: str
    team_id: UUID | None
    team_name: str | None
    department_name: str | None
    manager_id: UUID | None
    group: Literal["hr", "admin", "manager", "employee"]
    leads_team: bool


class MeetingPreference(Input):
    meeting_provider: Provider


MemberLeaveView = Literal["none", "today", "dates", "details"]
ManagerLeaveScope = Literal["reports", "team", "team_and_below"]


class LeaveNumbersPatch(Input):
    leave_days_per_quarter: Annotated[int, Field(strict=True, ge=0, le=30)] | None = None
    leave_carry_limit: Annotated[int, Field(strict=True, ge=0, le=120)] | None = None
    escalate_after_days: Annotated[int, Field(strict=True, ge=1, le=30)] | None = None


class TeamSettingsPatch(LeaveNumbersPatch):
    """For a team, null returns to the company value. Company values cannot be null."""
    member_leave_view: MemberLeaveView | None = None
    manager_leave_scope: ManagerLeaveScope | None = None


class CompanySettingsOut(Schema):
    member_leave_view: MemberLeaveView
    manager_leave_scope: ManagerLeaveScope
    leave_days_per_quarter: int
    leave_carry_limit: int
    escalate_after_days: int


class TeamSetting(Schema, Generic[T]):
    value: T
    source: Literal["team", "company"]
    company_value: T


class TeamSettingsOut(Schema):
    team_id: UUID
    team_name: str
    member_leave_view: TeamSetting[MemberLeaveView]
    manager_leave_scope: TeamSetting[ManagerLeaveScope]
    leave_days_per_quarter: TeamSetting[int]
    leave_carry_limit: TeamSetting[int]
    escalate_after_days: TeamSetting[int]

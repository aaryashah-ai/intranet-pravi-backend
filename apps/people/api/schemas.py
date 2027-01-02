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
# How the emergency contact is related to the person.
Relation = Literal["Father", "Mother", "Wife", "Husband", "Brother", "Sister", "Son", "Daughter", "Friend", "Other"]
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
    custom_role_id: UUID | None  # A role a super admin created. The role is employee then.
    custom_role_name: str | None


class UserDetail(UserSummary):
    permissions: list[str]


LeaveGroup = Literal["consultant", "support", "intern", "short_intern"]


class EmployeeFields(Input):
    job_title: Name
    joined_on: date
    team_id: UUID | None = None
    manager_id: UUID | None = None
    meeting_provider: Provider = "google_meet"
    leave_group: LeaveGroup = "consultant"
    left_on: date | None = None
    phone: ShortText | None = None
    personal_email: Email | None = None
    date_of_birth: date | None = None
    address: LongText | None = None
    emergency_contact_name: ShortText | None = None
    emergency_contact_relation: Relation | None = None
    emergency_contact_phone: ShortText | None = None
    blood_group: BloodGroup | None = None
    wedding_date: date | None = None


class UserCreate(Input):
    email: Email
    name: Name
    role: Role
    custom_role_id: UUID | None = None
    permissions: dict[str, StrictBool] = Field(default_factory=dict, max_length=100)
    employee: EmployeeFields | None = None
    application_id: UUID | None = None  # The application of the candidate who joined.


class UserPatch(Input):
    name: Name | None = None
    role: Role | None = None
    custom_role_id: UUID | None = None
    permissions: dict[str, StrictBool] | None = Field(default=None, max_length=100)


class PermissionChanges(Input):
    permissions: dict[str, StrictBool] = Field(max_length=100)


class PermissionOut(Schema):
    key: str
    name: str
    description: str
    default_roles: list[Role]
    area: str | None  # Empty for an old permission.
    area_name: str | None
    section: str | None
    action: Literal["read", "create", "update", "delete"] | None
    needs: list[str]
    is_old: bool


class RoleCreate(Input):
    name: Annotated[Name, Field(max_length=60)]
    description: ShortText = ""
    permissions: list[str] = Field(max_length=100)


class RolePatch(Input):
    name: Annotated[Name, Field(max_length=60)] | None = None
    description: ShortText | None = None
    permissions: list[str] | None = Field(default=None, max_length=100)


class BuiltInRole(Input):
    permissions: list[str] = Field(max_length=100)


class BuiltInRoleOut(Schema):
    role: Role
    permissions: list[str]


class RoleOut(Schema):
    id: UUID
    name: str
    description: str
    permissions: list[str]
    people: int  # How many accounts have it.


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


class TreePerson(Schema):
    id: UUID
    user_id: UUID
    name: str
    job_title: str
    under_id: UUID | None
    in_team: bool
    level: Literal["super_admin", "manager", "member"]
    reports_to: str | None


class TeamTreeOut(Schema):
    team_id: UUID
    has_manager: bool
    people: list[TreePerson]


class OwnTeamOut(Schema):
    team_id: UUID
    team_name: str
    people: list[TreePerson]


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
    leave_group: LeaveGroup  # Whether the leave policy covers them.
    phone: str | None
    personal_email: str | None
    date_of_birth: date | None
    address: str | None
    emergency_contact_name: str | None
    emergency_contact_relation: Relation | None
    emergency_contact_phone: str | None
    blood_group: BloodGroup | None
    wedding_date: date | None
    private_hidden: bool = False


class EmployeeCreate(EmployeeFields):
    user_id: UUID


class EmployeePatch(Input):
    job_title: Name | None = None
    joined_on: date | None = None
    team_id: UUID | None = None
    manager_id: UUID | None = None
    meeting_provider: Provider | None = None
    leave_group: LeaveGroup | None = None
    left_on: date | None = None
    phone: ShortText | None = None
    personal_email: Email | None = None
    date_of_birth: date | None = None
    address: LongText | None = None
    emergency_contact_name: ShortText | None = None
    emergency_contact_relation: Relation | None = None
    emergency_contact_phone: ShortText | None = None
    blood_group: BloodGroup | None = None
    wedding_date: date | None = None


class OwnRecordPatch(Input):
    phone: ShortText | None = None
    personal_email: Email | None = None
    date_of_birth: date | None = None
    address: LongText | None = None
    emergency_contact_name: ShortText | None = None
    emergency_contact_relation: Relation | None = None
    emergency_contact_phone: ShortText | None = None
    blood_group: BloodGroup | None = None
    wedding_date: date | None = None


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


LeaveEvery = Literal["month", "quarter", "half_year", "year"]
# The day of the first month of a period. Every month has a 28th.
CreditDay = Annotated[int, Field(strict=True, ge=1, le=28)]


class LeaveNumbersPatch(Input):
    leave_days: Annotated[float, Field(strict=True, ge=0, le=120, multiple_of=0.5)] | None = None
    leave_carry_limit: Annotated[int, Field(strict=True, ge=0, le=120)] | None = None
    escalate_after_days: Annotated[int, Field(strict=True, ge=1, le=30)] | None = None


class LeavePolicyPatch(LeaveNumbersPatch):
    saturdays_off: Annotated[list[Annotated[int, Field(strict=True, ge=1, le=5)]], Field(max_length=5)] | None = None
    leave_every: LeaveEvery | None = None
    leave_credit_day: CreditDay | None = None


class TeamSettingsPatch(LeaveNumbersPatch):
    """For a team, null returns to the company value. Company values cannot be null."""
    member_leave_view: MemberLeaveView | None = None
    manager_leave_scope: ManagerLeaveScope | None = None


class CompanySettingsPatch(TeamSettingsPatch, LeavePolicyPatch):
    """The schedule is the same for every team, so only the company has it."""


class LeaveNowOut(Schema):
    """The schedule in use until the chosen one starts."""

    days: float
    every: LeaveEvery
    until: date


class LeavePolicyOut(Schema):
    leave_is_active: bool  # False when ordinary leave was removed.
    leave_days: float  # Given each time.
    leave_every: LeaveEvery
    leave_now: LeaveNowOut | None  # Only while a new schedule is waiting to start.
    leave_credit_day: int
    leave_next_credit: date
    leave_carry_limit: int | None  # Null carries every unused day over.
    saturdays_off: list[int]  # Which Saturdays of a month are off: 1 to 5.
    escalate_after_days: int


class CompanySettingsOut(LeavePolicyOut):
    member_leave_view: MemberLeaveView
    manager_leave_scope: ManagerLeaveScope


class TeamSetting(Schema, Generic[T]):
    value: T
    source: Literal["team", "company"]
    company_value: T


class TeamSettingsOut(Schema):
    team_id: UUID
    team_name: str
    member_leave_view: TeamSetting[MemberLeaveView]
    manager_leave_scope: TeamSetting[ManagerLeaveScope]
    leave_days: TeamSetting[float]
    leave_carry_limit: TeamSetting[int | None]
    escalate_after_days: TeamSetting[int]

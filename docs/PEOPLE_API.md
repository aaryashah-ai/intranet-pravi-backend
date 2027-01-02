# Phase 2: shared people and organization APIs

Backend-only implementation of account/permission administration and the shared records
needed by recruitment and leave. Uses PRD A2, A6 and A8 plus employee/reporting foundations
from H1/H2. Frontend screens and staging acceptance are separate work. Employee document
storage and automatic hired-candidate conversion are not implemented by this phase.

All paths below start with `/api/v1/people`. Google session authentication is required.
Unsafe requests also require Django's CSRF cookie and `X-CSRFToken`; obtain a token from
`GET /accounts/csrf/`. Test sessions exist only in automated fixtures. There is no public
registration or development login header.

## Accounts and powers

| Method and path | Access and behavior |
|---|---|
| `GET /permissions/` | `people.manage`; fixed catalog of powers; `default_roles` lists the roles that come with each |
| `GET /users/` | `people.manage`; paginated work-account summaries |
| `POST /users/` | `people.manage`; creates account with its role's powers, optional additional access (super admin only) and employee record atomically. `application_id` links a candidate who joined, and also needs `candidates.manage` |
| `GET /users/{user_id}/` | `people.manage`; account and explicit permission keys |
| `PATCH /users/{user_id}/` | `people.manage`; name, role, created role (super admin only) and optional additional access (super admin only) |
| `PATCH /users/{user_id}/permissions/` | Super admin with `people.manage`; atomic batch of additional access, preserving unmentioned powers |
| `POST /users/{user_id}/deactivate/` | `people.manage`; idempotent deactivation |

Only a super admin can create or modify admin/super-admin accounts. A delegated
`people.manage` power allows other roles to administer ordinary employee and HR accounts;
the displayed role alone grants no administration power. Nobody can change their own
powers, change their own role or deactivate themselves. An active super admin must remain.

The role decides the access. Creating an account gives everything its role comes with, even when the
creating admin does not hold those powers. A `PATCH` that includes `role` gives everything that role comes
with, and removes what only the previous role gave. Sending the current role gives back anything missing, for
example on HR accounts created before migration `0016`. A `PATCH` without `role` leaves role access alone.

`permissions` is additional access: powers beyond the role. Only a super admin can give or remove them (403
otherwise). A power that comes with the role cannot be removed on its own (400); change the role instead.
Additional access stays when the role changes. If the new role already comes with it, it counts as role access
from then on, and a later role change removes it. Reserved settings/skip/admin-creation privileges are not in
the catalog. `calls.log` is HR-only and requires `pay.view`, `leave.approve` requires `leave.requests`, and `leave.types` requires `leave.manage`. Giving one without
the other, or taking away the needed one alone, returns 400. Batches handle the order themselves.

Someone whose own role is `employee` cannot give the HR role, even with `people.manage`. Otherwise they could make an account
with more access than their own.

Example create body (use the real configured company domain):

```json
{
  "email": "new.person@example.test",
  "name": "Example Person",
  "role": "employee",
  "permissions": {"reviews.do": true},
  "employee": {
    "job_title": "Engineer",
    "joined_on": "2026-01-01"
  }
}
```

Optional `team_id` and `manager_id` are employee/team UUIDs, not user UUIDs. A failed
additional access or profile validation rolls back the entire account and its audit records.
Emails are trimmed, normalized and checked against exact company domains. Duplicate
case-insensitive emails return 409. Login email, active state and Google subject are not
accepted as generic patch fields. Use the deactivation operation for offboarding.

Example additional access patch:

```json
{"permissions": {"reviews.do": true, "interviews.take": false}}
```

## Created roles

| Method and path | Access and behavior |
|---|---|
| `GET /roles/` | `people.manage`; name, description, `permissions` and `people`, the number of accounts |
| `POST /roles/` | Super admin; `name`, optional `description`, and `permissions` |
| `PATCH /roles/{id}/` | Super admin; changes the role and everyone who has it |
| `DELETE /roles/{id}/` | Super admin; 409 while anyone still has it |
| `PATCH /roles/built-in/{role}/` | Super admin; `permissions` of `employee`, `hr` or `admin`, for everyone who has that role |

A created role is a name with a set of permissions. Its people have the `employee` role and `custom_role_id`, so every check of a
role name treats them as employees. Give it with `custom_role_id` in `POST` or `PATCH /users/`, with the role `employee`. `null`, or
another built-in role, takes it away. Accounts return `custom_role_id` and `custom_role_name`.

- Changing a role gives and removes only what changed. Additional access given to one person stays, unless it needs
  something that was removed.
- Names are unique ignoring case and cannot be the name of a built-in role. A created role cannot include `calls.log`.
- Built-in roles keep their name. `super_admin` always has full access and cannot be changed (400), so there is always someone
  who can repair a mistake. What a built-in role gives is in `permissions.default_roles`.
- Changes to `employee` do not reach people with a created role.
- Every change is in the audit trail as `role.created`, `role.updated` or `role.deleted`.

## Departments and teams

| Method and path | Behavior |
|---|---|
| `GET /departments/` | Paginated departments; optional `active=true` or `active=false` |
| `POST /departments/` | Create with `name` and optional employee `head_id` |
| `GET /departments/{id}/` | Read an existing department, including retired ones |
| `PATCH /departments/{id}/` | Change `name`, `head_id` or `is_active` |
| `GET /teams/` | Paginated teams; optional `department_id` and effective `active` filter |
| `POST /teams/` | Create with `name`, required `department_id` and `manager_id` (an employee), optional `parent_team_id` |
| `GET /teams/{id}/` | Read existing team metadata |
| `GET /teams/{id}/tree/` | `departments.manage`; who stands under whom, see below |
| `PATCH /teams/{id}/` | Change those fields or `is_active` |

Writes require `departments.manage`, independently of `people.manage`. Organizational
reads require at least one of people/department administration, job/candidate management,
review assignment, interview scheduling or leave administration. An ordinary employee
without those powers uses their own profile instead of a global administrative list.

### Team tree

Every tree has the same shape: a super admin, the team's manager under them, and then everyone else.

- **On top:** the super admin whom the manager reports to, directly or through others. Otherwise the first super admin.
- **Manager:** under the super admin. Someone in the team whom the manager reports to stands between the two.
- **Everyone else:** by reporting line below the manager. Whoever reports to someone outside that line stands under the manager.
- `reports_to` names a person's own manager where that is not who they stand under. That person still approves their leave.

**For everyone in a team:** `GET /my-teams/` returns the trees of the open teams a person is in or manages, cut off at the person
directly above them. They see that person, everyone under that person, and nobody higher up. `reports_to` is only filled for themselves.

Each person has `under_id`, `level` (`super_admin`, `manager` or `member`) and `in_team`. To keep this shape:

- A team needs a manager, who cannot be a super admin (400). Teams from before this rule can still be changed otherwise, and
  have `has_manager: false`.
- Someone saved in a team without a manager of their own gets the team's manager. The team's manager gets a super admin.

Department names are unique ignoring case. A parent team must be active and in the same
department; self and descendant parents are refused. Team names follow the schema's
unique-name constraint. Heads/managers must be active, currently employed people when assigned.

Moving a team changes its entire subtree's department in one transaction. Employees inherit
that department from their team without copying department_id into employee rows. If the
moving team has a parent outside that subtree, supply a suitable new parent or
`"parent_team_id": null` in the same patch. Each changed team gets an audit event.

Retiring a team retires its descendants. Reactivating a parent leaves intentionally retired
children retired; reactivate children explicitly afterward. Retiring a department makes its
teams unselectable without deleting or changing their historical links. Team list
`selectable` means both team and department are active; `active` filters this effective
value, while `is_active` preserves the team's own retirement flag.

Existing retired records remain readable. They cannot be selected for new teams or new
employee assignments. No hard-delete endpoint is exposed, preserving jobs and history.

## Leave rules and numbers

| Method and path | Behavior |
|---|---|
| `GET /team-settings/` | Company values. Any signed-in user |
| `PATCH /team-settings/` | Change company values. Super admin only. People with `leave.manage` change the numbers with [`PATCH /leave/settings`](LEAVE_API.md#overview) |
| `GET /teams/{id}/settings/` | One team's values. Its members and manager, `leave.manage`, `departments.manage` or super admin |
| `PATCH /teams/{id}/settings/` | Change one team's values. Super admin only |

| Setting | Allowed values |
|---|---|
| `member_leave_view` | `none`, `today`, `dates`, `details` |
| `manager_leave_scope` | `reports`, `team`, `team_and_below` |
| `leave_days` | Days given each time, whole or half. At most 10 for each month covered |
| `leave_every` | `month`, `quarter`, `half_year`, `year`. Company only |
| `leave_credit_day` | 1 to 28, the day of the first month of a period. Company only |
| `leave_carry_limit` | 0 to 120 |
| `escalate_after_days` | 1 to 30 working days |

Send only the settings to change. For a team, `null` returns to the company value, while `0` means zero:
`{"member_leave_view": "details", "leave_carry_limit": null}`. Company values cannot be `null`. A team response
gives each setting's `value`, `source` (`team` or `company`) and `company_value`.

Changes are audited with old and new values. Visibility changes apply to the next request. Number changes apply from
the next credit, expiry or escalation run, using each person's team at that time; past ledger entries stay.
Child teams do not inherit from their parent. [What the two visibility rules mean](LEAVE_API.md#who-sees-whose-leave).

## Employees, directory and reporting

| Method and path | Access and behavior |
|---|---|
| `POST /employees/` | `people.manage`; employee record for an existing active user |
| `GET /employees/` | `people.manage`; paginated private profiles within actor's administration scope |
| `GET /employees/me/` | Own private profile, or 404 if not yet provisioned |
| `PATCH /employees/me/` | Own personal details only: phone, personal_email, date_of_birth, address, wedding_date, the emergency contact fields and blood_group |
| `GET /employees/{employee_id}/` | Own profile or authorized people administrator; otherwise 404 |
| `PATCH /employees/{employee_id}/` | `people.manage`; update work/personal record within administration scope |
| `PATCH /employees/me/meeting-preference/` | Own meeting provider only |
| `GET /colleagues/` | Any signed-in user; current staff with name, title, team, department, manager, whether they manage a team (`leads_team`) and group (`hr`, `admin`, `manager`, `employee`). No contact details |
| `GET /my-teams/` | Any signed-in user; the [trees](#team-tree) of their own teams, from the person above them down |
| `GET /directory/` | Active employee work metadata for authorized selectors |
| `GET /direct-reports/` | Current user's active direct reports, using employees.manager_id |
| `GET /reporting-tree/` | Work metadata and manager IDs for people/department/leave administrators |

User IDs and employee IDs are distinct. Admins cannot read or change another admin/super
admin's private employee record. People administrators can read their own private record;
every user can read their own. SQL ownership predicates enforce private reads. No arbitrary
actor ID, role, Google identity, user link or hiring application link is accepted in a profile patch.

Employee creation needs `user_id`, `job_title` and `joined_on`. Optional fields are team,
manager, meeting_provider (`google_meet`, `zoom`, `in_person`), left_on, phone,
personal_email, date_of_birth, wedding_date, address, emergency_contact_name,
emergency_contact_relation (`Father`, `Mother`, `Wife`, `Husband`, `Brother`, `Sister`, `Son`, `Daughter`, `Friend` or `Other`),
emergency_contact_phone and blood_group (such as `O+`). date_of_birth must be in the past.

**Adding somebody** (`POST /users/` with `employee`): whoever may write private details has to send date_of_birth,
blood_group and the three emergency contact fields. The wedding date may be left out.

**Company email:** a new one has to end with the company's domain. The site fills in `firstname.lastname`, which can be
changed. Accounts that exist keep theirs. `/me/` gives the domain as `company_domain`.

**Mobile numbers** are Indian: ten digits starting with 6 to 9, with or without `+91`, kept as `+91 98765 43210`. A number
saved earlier is only checked when it is changed. The same holds for candidates and the answers of new joiners.
Dates use `YYYY-MM-DD`; left_on must not precede joined_on. Optional fields can be cleared
with null; required fields cannot. Leave the application link empty for existing staff.
The future hiring service owns conversion and linking, rather than a client-supplied ID.

Ending an employee record via left_on does not automatically deactivate its account.
Use the account deactivation endpoint when access must end; scheduled offboarding is
not part of this phase. Former staff and future joiners are excluded from current selectors.

The work directory returns IDs, display name, title, team/department, reporting manager
and meeting preference. It never returns phone, personal email, birth date, address,
blood group or emergency contacts. Full work-directory access requires people, department or leave
administration. Otherwise review assigners must request `?permission=reviews.do`, and
interview schedulers must request `?permission=interviews.take`. Those queries check the
current explicit grant, so revoking it removes that person immediately. Review/interview
participation alone does not permit listing everybody.

Reporting-tree rows include historical work records to preserve ancestor links, with no
private profile fields. The frontend can assemble a tree using id and manager_id. Managers
without administrative powers use their own direct-reports list. Manager status is a
relationship, not a new user role or an automatically granted administrative permission.

## Transactions, privacy and errors

Lists are `{items, total, limit, offset}` with default limit 50 and maximum 100; direct
reports and reporting-tree endpoints return work-record arrays. All API responses are
marked `private, no-store`. Request schemas reject unrecognized properties, malformed IDs
and invalid enum/boolean values. Permission booleans must be JSON true/false, not strings.

Semantic errors return 400, missing authentication 401, denied powers 403, missing/scoped
records 404, unique conflicts 409 and schema validation errors 422. Do not depend on raw
database exception text. Missing company-domain configuration prevents provisioning.

Every mutation and its audit records share a transaction. Permission rows record their
granting user. Other audits retain changed field names and structural old/new values
(IDs, role, active state, meeting preference); personal values are omitted to honor the
schema's permanent-audit privacy rule. A no-op does not create another audit event.

Infrequent people/organization writes use the same PostgreSQL transaction advisory lock
before any row locks. This prevents concurrent reparenting from creating a loop and
serializes account role/deactivation changes against organization changes. Future writers
must use the services or the same lock order. Leave workflows should not call people
mutation services while already holding leave/employee balance row locks.

No migration is required beyond 0003. This phase uses existing tables. Google credentials,
the real company domain, live browser testing and staging acceptance remain environment/
integration work; these APIs do not bypass Google login to make local development easier.

## Permissions: See, Add, Change and Remove

Since 2 January 2027 a permission is `area.action`, such as `jobs.update`. The actions are `read`, `create`, `update` and `delete`. The full list, what each
endpoint needs and why are in [CRUD_ACCESS_PLAN.md](CRUD_ACCESS_PLAN.md). In code they are constants in [permissions.py](../apps/common/permissions.py).
Where this page or another names an older key such as `people.manage`, read its parts from the table in section 5.1 of that plan.

- `GET /permissions/` returns `area`, `area_name`, `section`, `action`, `needs` and `is_old` for each, in the order of the grid.
- Every tick needs See in the same area, and some need another area too (`needs`). A change that leaves one out is refused.
- Closing a job, retiring a team or department, switching an email template off and setting a last working day need **Remove**, also when sent with `PATCH`.
- Without `personal_details.read` an employee record comes with its personal fields empty and `private_hidden: true`.
- **Until the old permissions are removed**, both kinds are stored. An old key sent to the API stands for all its parts, and an old one is held only while
  all its parts are. `manage.py check_permission_split` lists anything that does not match; it should list nothing.

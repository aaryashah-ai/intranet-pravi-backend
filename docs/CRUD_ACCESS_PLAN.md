# Plan: access by See, Add, Change and Remove (CRUD)

> **Status, 2 January 2027:** releases 1 and 2 are built and tested on a local machine. Nothing is committed or on staging. Release 3 comes about a week after 2.
> Ask Sarthi reached `main` the same day and is included. Differences from the plan are in section 15.
> It covers both repositories: `intranet-pravi-backend` and `intranet-pravi` (frontend).

## 1. In short

Today one permission often covers a whole area. `people.manage` lets somebody see, add, edit **and** deactivate people, so you
cannot make a role that only looks. After this change each area has up to four ticks:

| Tick | CRUD | Meaning |
|---|---|---|
| **See** | Read | Open the list and the details |
| **Add** | Create | Make a new one |
| **Change** | Update | Edit one that exists |
| **Remove** | Delete | Take it out of use. Section 4.3 says what that means for each area |

**There are no other kinds of ticks.** Approving leave, giving roles, offers, reviewing and interviewing are areas of their own with the same four ticks (section 4.2).

- **22 broad permissions become 60 precise ones** in 26 areas.
- **Nobody gains or loses access on the day it goes live.** Everybody gets all the parts of what they hold now. After that a super admin
  can take parts away.
- **Roles, additional access and the four built-in roles stay.** Only the list of things you can tick changes.
- **It goes live in three releases**, so the site stays online and the first two can be undone.

## 2. Decisions to confirm

The plan is written with the recommended answers.

| # | Question | Recommended | Why |
|---|---|---|---|
| 1 | Do Add, Change and Remove always include See? | **Yes.** Ticking one also ticks See | Nobody can edit what they cannot open |
| 2 | Are personal details (address, phone, birth date, emergency contact) separate from See people? | **Yes**, a row of their own | "See people" will be given to more roles, and they should not get home addresses with it |
| 3 | Is giving somebody a role separate from Change people? | **Yes**, an area of its own: Roles of people | Otherwise somebody who may only correct a job title could make an HR account |
| 4 | Are offers separate from Change candidates? | **Yes**, an area of its own: Offers | Somebody can move candidates along without speaking for the company |
| 5 | Can roles and additional access be given to others? | **No**, they stay with super admins | Whoever edits roles can give themselves everything |
| 6 | Do the hiring settings and the "who sees whose leave" settings stay with super admins? | **Yes**, as now | They can become ticks later without another conversion |
| 7 | Are approving, verifying, offers, reviewing and interviewing also See, Add, Change or Remove? | **Yes**, decided on 2 January 2027 | One kind of tick for everything |

## 3. How it works today

### 3.1 The pieces

| Piece | Where | What it does |
|---|---|---|
| 20 permissions | table `permissions` | The list. `default_roles` says which built-in roles come with each |
| Built-in roles | `users.role` | `super_admin`, `admin`, `hr`, `employee` |
| Created roles | tables `roles`, `role_permissions`, and `users.custom_role_id` | A name with a set of permissions. The person's built-in role is `employee` |
| What a person holds | table `user_permissions` | The only thing that is checked. Role changes add and remove rows here |
| API checks | `require_permission`, `has_permission` | In the services and some routes |
| Database checks | 14 row level security policies, 2 functions | `app_has_permission('…')` for leave, balances, documents and onboarding |
| Lists of people | SQL in `queries/` | Who can be picked as reviewer, who gets a notification, who stands in |
| Screens | `src/shared/lib/access.ts` in the frontend | Hides pages and buttons. The backend checks everything again |

### 3.2 What is wrong with it

1. **No view-only access.** Jobs, people, teams, onboarding, interviews and email templates can only be given whole.
2. **Broad permissions are used for unrelated things.** `candidates.manage` covers reading, importing, moving, rejecting, emails and offers.
3. **Dependencies are written twice**: `NEEDS` in [accounts.py](../apps/common/services/accounts.py) and in the frontend's `access.ts`.
4. **The list of permissions is written twice** too, and the two already differ (section 12).

### 3.3 What stays exactly the same

CRUD answers "**what** may this person do". It does not answer "**with whose records**". These rules come from who somebody is, not from a
tick, and do not change:

- Everybody sees and edits their own profile, asks for leave, and sees their own balance.
- A manager sees and decides the leave of their people, without any permission.
- A reviewer sees only candidates given to them, and an interviewer only their interviews.
- New joiners only reach their own forms.
- Nobody decides their own leave, changes their own role, or deactivates themselves. HR cannot change their own balance; a super admin can.
- Only a super admin opens or changes the accounts of admins and super admins. One active super admin must always remain.
- Only HR logs screening calls.

## 4. The new permissions

### 4.1 The grid

The names are the ones the screens show since `0049_clearer_access_names`. The keys did not change.

A key is always `area.action`: `jobs.read`, `jobs.create`, `jobs.update`, `jobs.delete`. **–** means the action does not exist in the
product, so no tick is shown.

| Section | Area (key) | See `read` | Add `create` | Change `update` | Remove `delete` |
|---|---|:-:|:-:|:-:|:-:|
| People | Employees (`people`) | ✓ | ✓ | ✓ | ✓ |
| People | Employees' private details (`personal_details`) | ✓ | – | ✓ | – |
| People | Assign roles (`user_roles`) | – | – | ✓ | – |
| People | Departments and teams (`departments`) | ✓ | ✓ | ✓ | ✓ |
| People | New joiners (`onboarding`) | ✓ | ✓ | ✓ | ✓ |
| People | Approve new joiners (`joiner_verification`) | – | – | ✓ | – |
| People | Onboarding form templates (`onboarding_forms`) | ✓ | ✓ | ✓ | ✓ |
| HRMS | All leave requests (`leave_requests`) | ✓ | – | – | – |
| HRMS | Approve escalated leave (`leave_approvals`) | – | – | ✓ | – |
| HRMS | All leave balances (`leave_balances`) | ✓ | – | ✓ | – |
| HRMS | Leave policy (`leave_policy`) | everyone | – | ✓ | – |
| HRMS | Leave types (`leave_types`) | everyone | ✓ | ✓ | ✓ |
| HRMS | Holidays (`holidays`) | everyone | ✓ | ✓ | ✓ |
| ATS | Jobs (`jobs`) | ✓ | ✓ | ✓ | ✓ |
| ATS | All candidates (`candidates`) | ✓ | ✓ | ✓ | – |
| ATS | Offers and joining (`offers`) | ✓ | ✓ | ✓ | – |
| ATS | Assign reviewers (`review_assignments`) | – | ✓ | – | – |
| ATS | Act as reviewer (`my_reviews`) | – | – | ✓ | – |
| ATS | All interviews (`interviews`) | ✓ | ✓ | ✓ | ✓ |
| ATS | Act as interviewer (`my_interview_feedback`) | – | ✓ | – | – |
| ATS | Screening calls and salary (`calls`) | ✓ | ✓ (HR only) | – | – |
| ATS | Confidential interview feedback (`confidential_feedback`) | ✓ | – | ✓ | – |
| ATS | Interview feedback forms (`feedback_forms`) | ✓ | – | ✓ | – |
| ATS | Email templates (`email_templates`) | ✓ | ✓ | ✓ | ✓ |
| Assistant | Ask Sarthi (`assistant`) | – | ✓ | – | – |
| Assistant | Ask Sarthi usage (`assistant_usage`) | ✓ | – | – | – |

That is 60 permissions in 26 areas.

### 4.2 Areas that need a word of explanation

These are actions rather than lists of things. Each is an area of its own, so that it can be given without the area it belongs to.

| Area and tick | What it allows | Why it is a row of its own |
|---|---|---|
| Assign roles: Change | Give or change somebody's role, and make an account with any role except Employee | Giving a role gives power |
| Approve new joiners: Change | Approve a new joiner, which makes the employee record and opens the whole intranet | HR can prepare somebody without being the one who approves |
| Approve escalated leave: Change | Approve or reject leave that moved to HR, and take back approved leave | You asked for seeing and approving to be separate |
| Offers and joining: See | See the offer calls: who called, when, and the result | Goes with the other two |
| Offers and joining: Add | Log an offer call, and send the offer email | Speaks for the company |
| Offers and joining: Change | Record the answer, the joining date, and joined or did not join | Ends the hiring |
| Assign reviewers: Add | Give resumes to reviewers | Gives work to others |
| Act as reviewer: Change | Be chosen as a reviewer, and decide on those resumes and approvals | **Only what was given to this person** |
| Act as interviewer: Add | Be chosen as an interviewer, see those interviews, and give feedback | **Only this person's own interviews** |
| Ask Sarthi: Add | Ask Sarthi questions. It gives no access of its own | Every person has it; it can be taken from a created role |

**"Act as" in the name matters.** Every other tick is about everybody's records. These two never open somebody else's, which is why they are
not ticks in the All interviews row or in Assign reviewers. They are what puts a person in the reviewer or interviewer search: Assign
reviewers only lets somebody hand resumes to others.

The step a candidate is at, such as "Offer sent", is still visible with See all candidates, as now. Only the offer calls need See offers and joining.

### 4.3 What Remove does

The intranet hardly ever erases rows, because history and the audit trail must stay true. **That does not change, and no new database
right to delete is needed.**

| Area | Remove means |
|---|---|
| People | Deactivate the account, or set the last working day, because access ends the day after |
| Departments and teams | Retire, or bring back |
| New joiners | "Did not join": the login closes and documents are deleted after 30 days, as now |
| Onboarding form templates | Remove from the list. Forms already sent keep their questions |
| Leave types | Remove, or bring back. Earlier requests stay |
| Holidays | Really deleted, as now |
| Jobs | Close, or open again |
| Interviews | Cancel |
| Email templates | Switch off, or on again |

**Important:** for people, teams, jobs and email templates this happens today through the same `PATCH` address as an ordinary edit. The
service must look at **which field changes**, or somebody with only Change could still close a job:

| Field in the `PATCH` | Needs |
|---|---|
| `left_on` on an employee | `people.delete` |
| `role`, `custom_role_id` on an account | `user_roles.update` |
| address, phone, birth date and the other private fields | `personal_details.update` |
| `is_active` on a department, team or email template | `departments.delete`, `email_templates.delete` |
| `status` of a job, when it becomes `closed` or stops being `closed` | `jobs.delete`. Publishing a draft and putting a job on hold are `jobs.update` |
| everything else | `….update` |

When one `PATCH` has fields of several kinds, all the permissions are needed, otherwise nothing is saved.

### 4.4 What needs what

Two rules, both checked by the backend on every save:

1. **Every tick in a row needs See in the same row**, where See exists.
2. **These also need something from another row:**

| This | Also needs | Because |
|---|---|---|
| `personal_details.read` | `people.read` | They are on the person's page |
| `user_roles.update` | `people.update` | The role is part of the account |
| `onboarding.create` | `people.create` | Starting makes the login. Already so today |
| `leave_approvals.update` | `leave_requests.read` | Nobody decides what they cannot read. Already so today |
| `joiner_verification.update` | `onboarding.update`, `people.create` | Verifying makes the employee record. Already so today |
| `leave_types.create` | `leave_policy.update`, `leave_balances.update` | A new type can credit days to everyone at once |
| `leave_types.update`, `leave_types.delete` | `leave_policy.update` | As today: `leave.types` needs `leave.manage` |
| `offers.read` | `candidates.read` | Offers are on the candidate's page |
| `offers.create`, `offers.update` | `candidates.update` | An offer moves the candidate to another step |

`my_reviews.update`, `my_interview_feedback.create` and `review_assignments.create` need nothing else, so an ordinary employee can still be a reviewer who sees only their own candidates.

Ticking something also ticks what it needs. Unticking something also unticks whatever needs it, so clearing See clears the rest of the row.

## 5. From old to new

### 5.1 The split

Each new key comes from exactly one old key. That is what makes "nobody gains or loses access" easy to prove.

| Old permission | Becomes |
|---|---|
| `people.manage` | `people.read`, `people.create`, `people.update`, `people.delete`, `user_roles.update`, `personal_details.read`, `personal_details.update` |
| `departments.manage` | `departments.read`, `departments.create`, `departments.update`, `departments.delete` |
| `onboarding.manage` | `onboarding.read`, `onboarding.create`, `onboarding.update`, `onboarding.delete`, `joiner_verification.update`, `onboarding_forms.read`, `onboarding_forms.create`, `onboarding_forms.update`, `onboarding_forms.delete` |
| `leave.requests` | `leave_requests.read` |
| `leave.approve` | `leave_approvals.update` |
| `leave.view` | `leave_balances.read` |
| `leave.manage` | `leave_balances.update`, `leave_policy.update` |
| `leave.types` | `leave_types.create`, `leave_types.update`, `leave_types.delete` |
| `holidays.manage` | `holidays.create`, `holidays.update`, `holidays.delete` |
| `jobs.manage` | `jobs.read`, `jobs.create`, `jobs.update`, `jobs.delete` |
| `candidates.manage` | `candidates.read`, `candidates.create`, `candidates.update`, `offers.read`, `offers.create`, `offers.update` |
| `interviews.schedule` | `interviews.read`, `interviews.create`, `interviews.update`, `interviews.delete` |
| `pay.view` | `calls.read` |
| `calls.log` | `calls.create` |
| `feedback.confidential` | `confidential_feedback.read`, `confidential_feedback.update` |
| `forms.edit` | `feedback_forms.read`, `feedback_forms.update` |
| `templates.edit` | `email_templates.read`, `email_templates.create`, `email_templates.update`, `email_templates.delete` |
| `ai.use` | `assistant.create` |
| `ai.manage` | `assistant_usage.read` |
| `reviews.assign` | `review_assignments.create` |
| `reviews.do` | `my_reviews.update` |
| `interviews.take` | `my_interview_feedback.create` |

**Two exceptions to check while migrating:**

- **Somebody with `leave.manage` but not `leave.view`** also gets `leave_balances.read`. They can already see balances today, so this is
  not new access.
- **Somebody with `onboarding.manage` but not `people.manage`** cannot start or verify anybody today. They do not get `onboarding.create` or
  `joiner_verification.update`, because the rule in 4.4 would not allow it.

### 5.2 The built-in roles on the first day

C = Add, R = See, U = Change, D = Remove. This is what the standard roles give. **The migration does not use this table. It reads what each role
really has in that database**, because a super admin may have changed the built-in roles on staging.

| Area | Super admin | Admin | HR | Employee |
|---|---|---|---|---|
| Employees | CRUD | CRUD | CRUD | – |
| Employees' private details | RU | RU | RU | – |
| Assign roles | U | U | U | – |
| Departments and teams | CRUD | CRUD | CRUD | – |
| New joiners | CRUD | – | CRUD | – |
| Approve new joiners | U | – | U | – |
| Onboarding form templates | CRUD | – | CRUD | – |
| All leave requests | R | – | R | – |
| Approve escalated leave | U | – | U | – |
| All leave balances | RU | R | RU | – |
| Leave policy | U | – | U | – |
| Leave types | CUD | – | – | – |
| Holidays | CUD | CUD | CUD | – |
| Jobs | CRUD | CRUD | CRUD | – |
| All candidates | CRU | CRU | CRU | – |
| Offers and joining | CRU | CRU | CRU | – |
| Assign reviewers | C | C | C | – |
| Act as reviewer | U | – | – | – |
| All interviews | CRUD | – | CRUD | – |
| Act as interviewer | C | – | – | – |
| Screening calls and salary | R | – | CR | – |
| Confidential interview feedback | RU | RU | RU | – |
| Interview feedback forms | RU | RU | RU | – |
| Email templates | CRUD | CRUD | CRUD | – |
| Ask Sarthi | C | C | C | C |
| Ask Sarthi usage | R | – | – | – |

An employee who reviews or interviews has Act as reviewer or Act as interviewer as additional access, as today.

Admins and super admins stay limited in two ways that are not ticks: only HR logs calls, and only super admins touch the accounts of admins.

## 6. Database

### 6.1 Migration 1: add the new permissions

It gets the next free number. `0042` is taken by Microsoft sign-in, which is not merged yet, so this is `0043_crud_permissions` if that goes first.

1. **New table `permission_areas`**: `key`, `name`, `section`, `position`. One row for each row of the grid.
2. **New columns on `permissions`**: `area` (refers to `permission_areas`), `action`, `needs` (the keys from 4.4) and `is_old` (default false).
3. **Insert the 60 new permissions.** `default_roles` is **copied from the old permission in this database**, never written by hand.
4. **Mark the 22 old ones** with `is_old = true`. They stay for now.
5. **Copy what people hold**: for each old row in `user_permissions`, one row for each new part, with the same `granted_by` and `granted_at`.
   The same for `role_permissions`.
6. **Change 16 policies and 2 functions** to the new keys (6.2).
7. **Write one audit event for each person and role**, `permissions.split`, with the old and new keys. It is written by `record_event` in a
   `RunPython` step, as in migration `0030`, because plain SQL would break the audit chain.
8. Run [grants.sql](../deployment/sql/grants.sql) afterwards, as after every migration. `permission_areas` is covered by it, and no `DELETE` right is added.

**The old version keeps working** while the new one starts, because everybody holds both the old and the new keys. So the migration gets
`keeps_old_version_working = True` with a comment that says why. Otherwise the site pauses for about half a minute.

The `_down.sql` puts the 16 policies and functions back, and deletes the new grants, permissions, columns and table, in that order.

### 6.2 Policies and functions

The database must ask for exactly the same permission as the API. If the two differ, people see empty lists or get errors that say nothing.

| Policy or function | Today | New |
|---|---|---|
| `leave_requests_read` | `leave.requests`; `leave.manage` for credited days | `leave_requests.read`; `leave_balances.update` |
| `leave_requests_change` | `leave.approve`; `leave.manage` for credited days | `leave_approvals.update`; `leave_balances.update` |
| `leave_requests_credit_birthday` | `leave.manage` | `leave_balances.update` |
| `leave_entries_read` | `leave.manage`, `leave.view` or `leave.approve` | `leave_balances.read` or `leave_approvals.update` |
| `leave_entries_append` | `leave.manage`; `leave.approve` for that leave | `leave_balances.update`; `leave_approvals.update` |
| `leave_withdrawals_read` | `leave.requests` | `leave_requests.read` |
| `leave_withdrawals_decide` | `leave.approve` | `leave_approvals.update` |
| `leave_documents_read` | `leave.requests` | `leave_requests.read` |
| `onboardings_read` | `onboarding.manage` or `candidates.manage` | `onboarding.read` or `candidates.read` |
| `onboardings_start` | `onboarding.manage` | `onboarding.create` |
| `onboardings_change` | `onboarding.manage` or `candidates.manage` | `onboarding.create`, `.update`, `.delete` or `joiner_verification.update`, or `candidates.update` or `offers.update` |
| `onboarding_answers_all` | one policy for everything | **Split in three**: see `onboarding.read`; add `onboarding.create` or `.update`; change `onboarding.update` or `joiner_verification.update` |
| `onboarding_files_all` | one policy for everything | **Split in three** in the same way |
| `stored_files_save` | `onboarding.manage` | `onboarding.update` |
| `ai_tool_calls_read`, `ai_usage_read` | `ai.manage` | `assistant_usage.read` |
| `app_leave_access()` | `leave.requests` | `leave_requests.read` |
| `app_leave_days()` | `leave.manage` or `leave.view` | `leave_balances.read` |

The parts about the person themselves, their manager, and the joiner's own form stay in each policy word for word. Policies for `pravi_jobs` do not change.

Two traps:

- PostgreSQL must be able to **see** a row to change it or return it. That works because every tick here also needs the See of what it changes (4.4).
- Starting an onboarding also writes the first answers, so `onboarding.create` needs the add policy on `onboarding_answers`.

### 6.3 Migration 2: remove the old permissions

Only in the third release (section 9), in this order because the links are `RESTRICT`: old rows in `user_permissions`, then `role_permissions`, then
`permissions`, then the column `is_old`. Its `_down.sql` gives an old permission back only to people who hold **all** of its parts, so going back never
gives anybody more than they had.

### 6.4 Not in this plan

Recruitment, people and role tables have no row level security today and are protected by the API alone. That is true now and stays true. Adding it is
worthwhile, but it is a separate security task.

## 7. Backend

### 7.1 One list of permissions

- **New `apps/common/permissions.py`**: every key as a constant, such as `JOBS_UPDATE = 'jobs.update'`. All code and SQL parameters use it, so a typing
  mistake becomes an error at start instead of a silent "no access".
- **`NEEDS` is removed** from `accounts.py`. The rules are read from `permissions.needs`.
- The constants `LEAVE_*_PERMISSION` in [leave_rules.py](../apps/hrms/services/leave_rules.py) and `PERMISSION` in the onboarding services point to the new list.
- `require_permission` and `has_permission` stay. A new `require_any` replaces the seven hand-written `any(has_permission(…))` checks for a 403.

### 7.2 Every endpoint

"Own rules" means the check depends on who the person is and does not change (section 3.3).

**People** (`/people/`)

| Endpoint | Today | New |
|---|---|---|
| `GET /users/`, `GET /users/{id}/`, `GET /employees/`, `GET /employees/{id}/` | `people.manage` | `people.read`. Private fields only with `personal_details.read` |
| `GET /permissions/`, `GET /roles/` | `people.manage` | `people.read` |
| `POST /users/`, `POST /employees/` | `people.manage` | `people.create`. Any role except Employee also needs `user_roles.update`; private fields need `personal_details.update` |
| `PATCH /users/{id}/`, `PATCH /employees/{id}/` | `people.manage` | By field (4.3) |
| `POST /users/{id}/deactivate/` | `people.manage` | `people.delete` |
| `PATCH /users/{id}/permissions/` | super admin | super admin |
| `POST`, `PATCH`, `DELETE /roles/…`, `PATCH /roles/built-in/{role}/` | super admin | super admin |
| `GET /departments/…`, `GET /teams/…` | any of nine | Any of: `people.read`, `departments.read`, `jobs.read`, `candidates.read`, `review_assignments.create`, `interviews.read`, `leave_balances.read`, `leave_requests.read` |
| `GET /teams/{id}/tree/` | `departments.manage` | `departments.read` |
| `POST /departments/`, `POST /teams/` | `departments.manage` | `departments.create` |
| `PATCH /departments/{id}/`, `PATCH /teams/{id}/` | `departments.manage` | `departments.update`, or `.delete` for `is_active` |
| `GET /reporting-tree/` | `people.manage`, `departments.manage` or `leave.manage` | `people.read`, `departments.read` or `leave_balances.update` |
| `GET /directory/` | several | `people.read`, `departments.read`, `leave_balances.read` or `leave_requests.read`. To pick a reviewer: `review_assignments.create` or `candidates.update`. To pick an interviewer: `interviews.create`, `interviews.update` or `candidates.update` |
| `GET /teams/{id}/settings/` | `leave.manage`, `departments.manage`, own team | `leave_policy.update`, `departments.read`, own team |
| `PATCH /team-settings/`, `PATCH /teams/{id}/settings/` | super admin | super admin |
| `/employees/me/…`, `/colleagues/`, `/my-teams/`, `/direct-reports/` | own rules | own rules |

**Private fields need care.** Without `personal_details.read` the answer must leave them out **and** say so (`"private_hidden": true`). If they came back as
empty, the form would show empty boxes and saving would erase the real values. The list of people leaves them out as well.

**New joiners** (`/onboarding/`)

| Endpoint | New |
|---|---|
| `GET /`, `GET /{id}/`, `GET /files/{id}/`, `GET /employees/{id}/` | `onboarding.read` |
| `GET /setup/`, `GET /address/`, `POST /` | `onboarding.create` and `people.create`; `user_roles.update` for another role than Employee; `candidates.update` when it starts from a candidate |
| `PATCH /{id}/`, `/check/`, `/send/`, `/send-back/`, `/practice-link/` | `onboarding.update`. Another role needs `user_roles.update` |
| `POST /{id}/try-again/` | `onboarding.update` and `people.create` |
| `POST /{id}/verify/` | `joiner_verification.update` and `people.create` |
| `POST /{id}/stop/` | `onboarding.delete`, and `people.delete` once there is an employee record |
| `GET /forms/` | `onboarding_forms.read` or `onboarding.create`, because whoever starts somebody chooses forms |
| `POST /forms/`, `PUT /forms/{id}/`, `DELETE /forms/{id}/` | `onboarding_forms.create`, `.update`, `.delete` |
| `/my-onboarding/`, `/my-documents/`, `/welcome/` | own rules |

"Save as a template too" in the Start pop-up needs `onboarding_forms.create`. A form for one candidate only needs `onboarding.create`.

**HRMS** (`/hrms/`)

| Endpoint | Today | New |
|---|---|---|
| `GET /leave/requests`, `GET /leave/requests/{id}`, `GET /leave/documents/{id}/content` | own rules or `leave.requests` | own rules or `leave_requests.read` |
| `GET /leave/approvals`, approve, reject, withdrawal approve and reject | approver, or `leave.approve` once it moved to HR | approver, or `leave_approvals.update` |
| `POST /leave/requests/{id}/cancel` | own rules, `leave.approve`, or `leave.manage` for credited days | own rules, `leave_approvals.update`, or `leave_balances.update` |
| `GET /leave/balances`, and `/leave/balance` or `/leave/ledger` of somebody else | `leave.view` or `leave.manage` | `leave_balances.read` |
| `POST /leave/ledger/corrections`, `POST /leave/birthdays` | `leave.manage` | `leave_balances.update` |
| `POST /leave/jobs/credits`, `/jobs/year-end` | `leave.manage` | `leave_balances.update` |
| `POST /leave/jobs/escalate` | `leave.approve` | `leave_approvals.update` |
| `PATCH /leave/settings` | `leave.manage` | `leave_policy.update` |
| `POST /leave/types` | `leave.types` | `leave_types.create` |
| `PATCH /leave/types/{id}` | `leave.types`; numbers also `leave.manage` | Name: `leave_types.update`. Numbers: `leave_types.update` or `leave_policy.update` |
| `DELETE /leave/types/…`, `POST …/restore` | `leave.types` | `leave_types.delete` |
| `POST`, `PATCH`, `DELETE /holidays` | `holidays.manage` | `holidays.create`, `.update`, `.delete` |
| Dashboard, calendar, celebrations, own leave, sending a request, reading holidays, policy and types | everyone | everyone |

**ATS** (`/recruitment/`)

| Endpoint | Today | New |
|---|---|---|
| `GET /jobs/`, `/jobs/{id}/`, `/jobs/{id}/channels/`, `/channels/to-post/` | `jobs.manage` | `jobs.read` |
| `POST /jobs/`, `POST /jobs/{id}/versions/` | `jobs.manage` | `jobs.create` |
| `PATCH /jobs/{id}/`, `PATCH /jobs/{id}/channels/{platform}/` | `jobs.manage` | `jobs.update`, or `jobs.delete` to close or open again |
| `GET /applications/…`, `GET /resumes/{id}/content/`, history | `candidates.manage`, or own rules for reviewers and interviewers | `candidates.read`, or the same own rules. `interviews.read` shows candidates at the interview steps, as `interviews.schedule` does today |
| `GET /retention/`, `GET /applications/{id}/emails/` | `candidates.manage` | `candidates.read` |
| `GET /applications/{id}/offer-calls/` | `candidates.manage` | `offers.read` |
| `POST /imports/`, `/resume-zips/`, `/resume-zips/read/` | `candidates.manage` | `candidates.create` |
| `POST /moves/`, `/approvals/request/`, rejection and on hold emails | `candidates.manage` | `candidates.update` |
| `POST …/offer-calls/`, `/offer-email/` | `candidates.manage` | `offers.create` |
| `POST …/offer-answer/`, `/joining/` | `candidates.manage` | `offers.update` |
| `POST /reviews/assign-selected/` | `reviews.assign` | `review_assignments.create` |
| `/review-jobs/`, `/reviews/mine/`, `/reviews/{id}/decision/`, `/applications/{id}/approval/` | `reviews.do` | `my_reviews.update` |
| `GET …/calls/`, `GET /screening-callbacks/` | `pay.view` | `calls.read` |
| `POST …/calls/` | `calls.log`, HR only | `calls.create`, HR only |
| `GET …/interviews/`, `GET /interviews/{id}/` | `interviews.schedule`, `candidates.manage`, or own panel | `interviews.read`, `candidates.read`, or own panel |
| `POST /applications/{id}/interviews/` | `interviews.schedule` | `interviews.create` |
| `POST /interviews/{id}/reschedule/` | `interviews.schedule` or `candidates.manage` | `interviews.update` or `candidates.update` |
| `POST /interviews/{id}/confirm/`, `/retry-sync/`, `/emails/{id}/send-again/` | `interviews.schedule`; confirm also own panel | `interviews.update`; confirm also own panel |
| `POST /interviews/{id}/cancel/` | `interviews.schedule` | `interviews.delete` |
| `GET /interviews/{id}/feedback/` (confidential), `GET …/access/` | `feedback.confidential`, super admin, own rules | `confidential_feedback.read`, super admin, own rules |
| `PUT …/feedback/access/`, `PATCH …/confidential/` | `feedback.confidential`, own panel for the second | `confidential_feedback.update`, own panel for the second |
| `GET /jobs/{id}/feedback-forms/` | `forms.edit` | `feedback_forms.read` |
| `PUT`, `DELETE …/feedback-forms/{position}/`, `PUT /interview-rounds/{position}/questions/`, `POST …/feedback/questions/` | `forms.edit` | `feedback_forms.update`. Delete only returns to the standard form |
| `GET /settings/interviews/` | any of four, or super admin | `interviews.read`, `candidates.read`, `feedback_forms.read`, `my_interview_feedback.create`, or super admin |
| `GET /email-templates/` | `templates.edit`, or `candidates.manage` for active ones | `email_templates.read`, or `candidates.update` for active ones |
| `GET /automatic-emails/` | `templates.edit` | `email_templates.read` |
| `POST /email-templates/` | `templates.edit` | `email_templates.create` |
| `PATCH /email-templates/{id}/`, `PUT /automatic-emails/{key}/`, preview, test | `templates.edit` | `email_templates.update`, or `.delete` for `is_active` |
| `GET /settings/recruitment/` | `reviews.assign` or super admin | `review_assignments.create` or super admin |
| `PATCH /settings/recruitment/`, `PUT /settings/interviews/`, feedback skips and excuses | super admin | super admin |

**Ask Sarthi** (`/ai/`): every endpoint needs `assistant.create` instead of `ai.use`, and `GET /ai/usage/` needs `assistant_usage.read`. The tools and tasks in
`apps/assistant/` name `candidates.manage`, `jobs.manage`, `people.manage`, `leave.manage`, `forms.edit` and the interview permissions, and each takes the new key of
what it shows or does. Saved conversations remember the permissions they were made with, and are forgotten when one is gone. While both sets of keys exist nothing is
forgotten. Migration 2 replaces the stored old keys with their new ones first.

`/me/`, `/notifications/`, `/health/`, the public careers pages and both sign-ins have no permission and do not change. `/todo/` and `/pending-work/` show only
what the person may act on, so each line uses the key of its action.

### 7.3 Checks hidden in SQL

These do not call `require_permission`, so they are easy to forget. Each has a key written in the query:

| File | What it decides | New key |
|---|---|---|
| `recruitment/queries/workflow.py` | Who can be a reviewer; who hears about reviews | `my_reviews.update`, `review_assignments.create` |
| `recruitment/queries/interviews.py` | Who can interview; who hears about confidential feedback | `my_interview_feedback.create`, `confidential_feedback.update` |
| `recruitment/queries/applications.py`, `todo.py`, `jobs.py` | Whether the HR owner of a job still works on candidates | `candidates.update` |
| `recruitment/queries/automatic_emails.py`, `retention.py` | Who gets candidate emails and retention reminders | `candidates.update` |
| `onboarding/queries/onboardings.py`, `todo.py` | Who is in charge, and who stands in | `onboarding.update` |
| `hrms/queries/employees.py` | Who decides leave when there is no manager | `leave_approvals.update` |
| `hrms/services/notifications.py` | Who hears about birthdays, and about waiting leave | `leave_balances.update`, `leave_approvals.update` |
| `people/queries/employees.py` | The list to pick people from | The requested key |

The rule: **somebody is notified only about what they can act on.** So view-only people get no "please do this" notifications.

### 7.4 Roles and accounts

- `_switch`, `change_role_access` and `apply_role_access` work on any key and stay. Only the "needs" check changes.
- `GET /permissions/` also returns `area`, `section`, `action` and `needs`, and the areas in order. Old permissions are left out.
- `GET /me/` returns the new keys. In releases 1 and 2 also the old ones, for browser tabs that are still open. The filter that hides `onboarding.manage` while onboarding
  is off must hide every `onboarding.*`, `onboarding_forms.*` and `joiner_verification.*` key.
- Saving a role or additional access still sends a list of keys. In release 1 an old key is accepted and split. From release 2 it is refused with "Refresh the page", otherwise
  an old tab could undo fine settings.
- The jobs that act without a person, such as `credit_leave`, get `leave_balances.update` instead of `leave.manage`.
- `bootstrap_super_admin` reads `default_roles`, so it needs no change beyond a test. `seed_demo` names `reviews.do` and `interviews.take` and gets the new keys.

### 7.5 No way to climb

Smaller permissions open new ways to get more power than intended. These must be refused:

| Somebody with only… | tries to… | Result |
|---|---|---|
| `people.update` | change a role, their own or another | 403, needs `user_roles.update` |
| `people.create` | make an HR account | 403, needs `user_roles.update` |
| `user_roles.update`, role Employee | give the HR role | 403, as today |
| `people.update` | set a last working day, which locks the person out | 403, needs `people.delete` |
| `onboarding.create` | start somebody as HR | 403, needs `user_roles.update` |
| `jobs.update` | close a job by `PATCH` | 403, needs `jobs.delete` |
| `people.read` | read home addresses | Left out, with `private_hidden` |
| any of them | touch the account of an admin or super admin | 403, as today |

## 8. Frontend

### 8.1 The role page

The long list of switches becomes one grid, in the three sections People, HRMS and ATS:

```
 ATS                        See    Add    Change   Remove
 ──────────────────────────────────────────────────────────
 Jobs                       [x]    [x]     [x]      [ ]
 Candidates                 [x]    [ ]     [x]       –
 Offers                     [ ]    [ ]     [ ]       –
 Review assignments          –     [x]      –        –
 My reviews                  –      –      [ ]       –
 Interviews                 [x]    [x]     [x]      [x]
 My interview feedback       –     [ ]      –        –
 Pay and screening calls    [ ]     –       –        –
```

- Clicking the name of a row ticks or clears the whole row. Clicking See at the top does it for the section's column.
- Ticking Change also ticks See, and whatever else it needs in other rows. Unticking See clears the row. No help lines.
- "–" where the action does not exist, so nobody wonders why a box does nothing.
- "Log calls" appears only for the HR role, as now.
- "Start from a copy of…" stays. New beside it: **View only**, which ticks See in every row that has it, apart from Personal details, Pay and screening calls and Confidential feedback. Those are ticked by hand.
- The question before saving stays, and names the changes: "12 people lose: Remove jobs."

### 8.2 A person's page and additional access

- **Included with the role** stays grey and locked, as you asked. Instead of a long list, one line for each area: "Jobs: see, add, change". All four shows as "Jobs: full".
- **Additional access** uses the same grid. What the role gives is ticked, grey and locked; the rest can be ticked.

### 8.3 Shared code

| File | Change |
|---|---|
| `src/shared/lib/access.ts` | New `Permission` type. `NEEDS`, `PERMISSION_GROUPS` and `PERMISSION_NAMES` are removed: names, sections and rules come from `GET /permissions/`. Helpers such as `isStaff` and `usesPeople` use the new keys |
| `src/shared/lib/navigation.ts` | A tab shows with **See**: People, Teams, New joiners, and the pages behind the gear |
| `src/shared/api/people.ts`, `recruitment.ts` | New fields of `/permissions/`; what is loaded follows the See keys |
| `src/app/**/page.tsx` | 18 pages and layouts have an `AccessGate`. Pages that show something need See; "new" pages need Add |
| New `src/features/people/access-grid.tsx` | The grid, used by the role page and the additional access pop-up |

### 8.4 Screens that need a view-only form

Most work is here. These screens assume today that whoever opens them may also edit:

| Screen | With See only | Buttons by tick |
|---|---|---|
| People, one person | Details as text, no fields or Save | Add a person: Add. Edit: Change. Deactivate and last working day: Remove. Role cards: Roles of people. Personal details: their own row |
| Teams, one team | Tree and members | Create: Add. Edit: Change. Retire: Remove |
| New joiners, one joiner | Answers and files as text | Start: Add. Check, send back, send again: Change. Did not join: Remove. Verify: Joiner verification |
| Onboarding form templates | The questions as text | New form: Add. Edit: Change. Remove: Remove |
| Holidays | As employees see it | Add, Change, Remove separately, now one switch for all |
| Leave policy and types | As employees see it | Numbers: Change policy. Add type, rename, remove: the leave types row |
| Balances | The table | Add or remove days: Change |
| Jobs, one job | Details and candidates | Create and new version: Add. Edit, posting: Change. Close: Remove |
| Candidates, one candidate | File, history, feedback | Import: Add. Move, reject, hold, emails: Change. Offer buttons and offer calls: the Offers row. Send to reviewers: Review assignments |
| Interviews | Time, panel, history | Schedule: Add. Edit, confirm, send again: Change. Cancel: Remove |
| Feedback forms | The questions as text | Edit: Change |
| Email templates | The text and a preview | New: Add. Edit, test: Change. Switch off: Remove |

Buttons somebody cannot use are **hidden, not grey**, as everywhere in the intranet. The candidate buttons are all decided in
`src/features/recruitment/use-actions.tsx`, which makes that screen easier than it looks. Desktop only, as agreed.

### 8.5 When access changes while somebody works

The backend reads permissions again on every request, so a removed tick works at once. The open page still shows the old button until it is refreshed. Pressing it must
show "You no longer have access to this. Refresh the page." instead of a general error.

## 9. Order of work and releases

Staging runs the frontend commit that is named in `deployment/server/frontend-version`. That makes this order possible:

| Release | Backend | Frontend | What people notice |
|---|---|---|---|
| **1. New permissions underneath** | Migration 1, all checks, all tests. Old keys still accepted and kept in step | The one that is online now | Nothing |
| **2. New screens** | Names the new frontend commit. Old keys refused when saving | Grid, view-only screens, buttons | The new grid and view-only roles |
| **3. Clean up**, after about a week without problems | Migration 2. Old keys and the "in step" code removed | – | Nothing |

Each release is a new branch and new pull requests, and you merge.

**Keeping the old keys in step.** While both exist, every change also updates the old key: it is held only while **all** its parts are held. So going back to the version before never gives
back something that was taken away. This is one small function that release 3 deletes. One exception: for somebody without `people.create`, the old `onboarding.manage` does not need
`onboarding.create` and `joiner_verification.update`, because they never had those (5.1).

Steps inside release 1:

1. Write a test that records, for each built-in role and for people with each single permission, which endpoints answer today. Save the result **before** changing anything.
2. `permissions.py`, migration 1, policies, grants.
3. People and roles, then HRMS, onboarding, and ATS, each with its tests.
4. Compare with the result of step 1.

**Going back**

| When | How |
|---|---|
| The release does not start | The old version stays online by itself. It works, because everybody still holds the old keys |
| A problem after release 1 or 2 | Deploy the version before. The database can stay as it is |
| After release 3 | Run the `_down.sql` of migration 2 first, or restore the backup |

**On the day of release 1:** do not edit roles during the few minutes of the release. Afterwards run a check command (new, `check_permission_split`) that compares old and new keys for
everyone and lists differences. It should list none.

## 10. Tests

| Test | What it proves |
|---|---|
| **Before and after** | Every endpoint answers the same for each built-in role and each old permission. This is the most important one |
| **Every endpoint is in the list** | A table in the tests names the permission of each route. A new route without an entry fails the test |
| **One tick at a time** | For every CRUD permission: with it the action works; with only See it is 403; with nothing it is 403 |
| **Fields in a `PATCH`** | Each row of the table in 4.3, also mixed: nothing is saved when one part is not allowed |
| **No climbing** | Each row of 7.5 |
| **The database alone** | As `pravi_app`, each policy of 6.2 allows and refuses the right rows |
| **Code and list agree** | Every key in the code is in the table, and every key in the table is used |
| **Needs** | Saving a role without See is refused; taking See away takes the rest of the row |
| **Migration** | Up, down and up again on a copy, with changed built-in roles, created roles and additional access. The audit chain stays valid |
| **Nobody gets lost** | Notifications and stand-ins still find somebody |

About 280 places in 39 test files name a permission. Most can be changed by a script that uses the table in 5.1, and the rest by hand.

The frontend has no automatic tests, so it is checked in a browser with five people: view only, add only, change but not remove, a created role with additional access, and each built-in role. Plus
`tsc`, `eslint` and the build.

## 11. Documents to update

`PEOPLE_API.md`, `LEAVE_API.md`, `RECRUITMENT_API.md`, `REVIEW_AND_SCREENING_API.md`, `INTERVIEWS_AND_FEEDBACK_API.md`, `HIRING_STEPS_API.md`, `ONBOARDING_API.md`,
`LEAVE_DECISIONS.md`, `MESSAGES.md`, `GOOGLE_AUTH.md`, `MICROSOFT_AUTH.md`, `README.md` and `apps/recruitment/README.md` name old permissions or explain roles. Older plans stay as
they were written. The table in 5.1 stays in `PEOPLE_API.md`, because the audit trail keeps the old names forever.

## 12. Ask Sarthi

When this plan was first written, the frontend offered the assistant's two switches but the backend did not have them. Pull request #31 added the assistant to
the backend on 2 January 2027 and named the matching frontend, so that problem is gone. Its two permissions are the Assistant section of the grid.

## 13. Risks

| Risk | What we do |
|---|---|
| Somebody loses access on the day | The before and after test, the check command, and both sets of keys during two releases |
| Somebody gets more than before | Each new key comes from one old key only. 7.5 is tested |
| API and database ask for different things, and lists are empty | The table in 6.2, and tests as `pravi_app` |
| A form erases personal details it did not receive | `private_hidden`, and the backend refuses those fields |
| An old browser tab saves old keys | Split in release 1, refused from release 2 |
| The grid is too much for simple roles | Row and column clicks, "View only", and copying a role |
| A colleague adds a permission in the old style meanwhile | Release 1 is merged quickly, and the test for routes fails for anything not in the list |
| Migration numbers clash with Microsoft sign-in | That one is merged first |

## 14. Ready when

- A super admin can make a role that only sees jobs, candidates and people, without personal details, and its people find no button that fails.
- HR, admins and super admins can do exactly what they could before.
- Every row in the grid works alone, in the API and in the database.
- No old key is left in the code, the database or the screens, apart from the audit trail and the table in the documents.

## 15. As built

- **View-only screens** show the usual form with its fields greyed out and no Save button, rather than plain text.
- **The before and after comparison** (section 10) was run once: 27 kinds of people against 204 endpoints. One answer of 5,508 changed: somebody with the
  old onboarding access but without "Add people" is now told "not allowed" on Verify instead of "not found". It is not kept as a test, because it depends
  on the code from before the change. [test_crud_access.py](../apps/common/tests/test_crud_access.py) stays.
- **Releases 1 and 2 go out together**, in one pull request for each repository. Going back to the version before still works, because the old
  permissions are kept in step.
- **Old keys are still accepted** when saving a role or access (7.4). A page opened before the release could tick every part of a permission again.
  They are refused once release 3 removes them.
- `GET /permissions/` still returns the old permissions, marked `is_old`, for the screens that are online now.

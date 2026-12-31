# Plan: leave settings, withdrawal approval, roles and People screens

> **Status, 30 December 2026:** approved. All steps are built and tested, but not committed or deployed.
> It covers both repositories: `intranet-pravi-backend` and `intranet-pravi` (frontend).

## 1. Decisions

**Decided on 30 December 2026**

Added after these steps, on the same day: added leave types, the credit day (1st to 28th), unpaid days above the balance, approving part of a
request, and who decides a super admin's leave. They are described in [LEAVE_API.md](LEAVE_API.md) and [LEAVE_DECISIONS.md](LEAVE_DECISIONS.md),
and replace what this plan says about them.

| Topic | Decision |
|---|---|
| Leave types | Leave, birthday and **wedding** anniversary. Later the same day: a super admin, or whoever they give the access, can add more |
| Birthday and wedding anniversary | Only on the date itself. On a weekend or holiday there is **no day off that year**, and it never moves to another day |
| Holidays | **Admins can change them too**, like HR and super admins |
| Leave policy, and crediting or removing days | Only HR and super admins. Admins can look |
| How often leave is given | HR and super admins choose it in the policy table: monthly, quarterly, half-yearly or yearly |
| Documents for a leave request | Only while sending the request. Nobody adds one later |
| HRMS start page | A dashboard with birthdays, anniversaries and holidays, buttons, and numbers for My leave and My team |
| Who sees birthdays and anniversaries | On the dashboard, everyone sees everyone's: the name and the day, never the year. In the leave calendar, as before, only the person, their manager and HR |
| Joining in the middle of a period | Nothing is added until the next credit, as today. HR can add days by hand |
| Phone screens | Not now. New screens are made and checked for desktop only |
| Roles | A super admin can create roles, and change the access of created and built-in ones. Super admins always have full access |
| Seeing and approving leave | Separate access: `leave.requests` to see everyone's requests, `leave.approve` to decide those that moved to HR |
| Team tree | Always a super admin, the team's manager under them, and then everyone else. Every team needs a manager |
| Emails to the approver | Accept and Reject buttons. Accept approves at once and the employee gets an email. Reject opens the intranet for the reason |
| People list | One table in order of hierarchy, without the list of levels on the left |

No questions are open.

## 2. What was asked

| Request | Section |
|---|---|
| My team opens on the table | 4.1 |
| No approval cards on My team | 4.1 |
| Better "Add a person" page | 4.4 |
| People list under IAM Permissions is too cluttered | 4.5 |
| Holidays only for this year and next, also changed by admins | 4.2 |
| Balances for admins and super admins, on a separate page with a new name | 4.2 |
| Only HR and super admins change the leave policy and credit or remove days | 3 |
| 7 days each quarter to start with, plus 1 birthday and 1 wedding anniversary day a year | 5.3 |
| Withdrawing leave needs approval, a notification and an email | 5.1 |
| Choosing a team shows its people as a tree | 4.6 |
| Settings where a super admin creates roles, chooses their access and creates users | 4.7, 5.4 |
| The features in the reference images, not necessarily as separate tabs | Below |

| Reference feature | Where it will be |
|---|---|
| Define employee leave requests | My leave (exists) |
| Approve leave | My team table and History (exists, changed) |
| Manage holidays | Config & holidays |
| Customise leave policies | Config & holidays, Leave policy (new) |
| Employees manage their own leave | My leave, with withdrawal requests (changed) |

**Not included:** encashment, because every type in the reference says "No Encashment", and withdrawing only some days
of a request.

## 3. Pages and access

| Page | Address | Who opens it | Content |
|---|---|---|---|
| My leave | `/leave/overview` | Everyone | Balance, birthday and anniversary, calendar, own requests |
| My team | `/leave/approvals` | Managers, HR, super admin | Table (first), Calendar, History |
| **Config & holidays** | `/leave/config` | HR, admin, super admin | Holidays, Leave policy, Balances |
| **Team tree** | `/people/teams/{id}` | As for Teams today | The people of one team as a tree |
| **Settings** (IAM Permissions) | `/people/roles` | Super admin | Roles, and creating users |

| Action | Employee | Manager | Admin | HR | Super admin |
|---|---|---|---|---|---|
| Apply, and ask to withdraw own leave | Yes | Yes | Yes | Yes | Yes |
| Decide requests and withdrawals | No | Own people | Own people | Escalated ones | Escalated ones |
| See everyone's balances and the leave policy | No | No | **Yes** | Yes | Yes |
| Change holidays | No | No | **Yes** | Yes | Yes |
| Change the leave policy | No | No | No | Yes | Yes |
| Credit or remove days | No | No | No | Yes, not their own | Yes, also their own |
| Change who can see whose leave | No | No | No | No | Yes |
| Create roles and give them to people | No | No | No | No | Yes |

- **Leave policy and days** use the existing `leave.manage` permission, which HR and super admins have by default.
- **Holidays** get their own permission, `holidays.manage`, for admins, HR and super admins. Giving admins `leave.manage` instead
  would also let them change balances.
- **Looking** uses a new permission, `leave.view`, for admins, HR and super admins. It shows balances, but never the reasons
  for leave or documents.
- The leave code checks permissions, not role names. A super admin can still give `leave.manage` to someone else, so
  "only HR and super admin" holds until they do.

## 4. Screen changes

### 4.1 My team
- The table opens first. Calendar and History stay as they are.
- Requests and withdrawals waiting for the viewer are always at the top of the table, whatever month is shown. Without
  this, a January request would be hidden while December is open.
- Approve and Reject stay in the table row, with the reason. The "Waiting for your approval" cards go.
- The Everyone, Balances and Holidays tabs go. HR and super admins get a team and person filter instead, and their History
  shows everyone.
- `/leave/everyone`, `/leave/balances` and `/leave/holidays` redirect, so old links keep working.

### 4.2 Config & holidays
One page with three sections:

1. **Holidays:** a switch between this year and next. The page already loads only these two, but other years can still
   be added. The form and the backend will refuse them. Holidays already saved for other years stay.
2. **Leave policy:** the three leave types in a table with the number of days, how often they are given, when, the days a year and the
   most days that carry over. For leave, HR and super admins change the number (7), the schedule (quarterly) and the carry over (14)
   right in the table. A second small table has the working days before a request moves to HR (2). Birthday and wedding anniversary
   are always 1 a year on the date itself and cannot be changed. There is no way to add a type.
3. **Balances:** a table of everyone with days left, waiting and taken. Opening a person shows every change, with a
   "Credit or remove days" button for people with `leave.manage`.

Admins can change holidays. They see the leave policy and balances without buttons.

### 4.3 My leave
- Approved leave that has not started has "Ask to withdraw", which needs a reason.
- While it waits, the leave shows "Withdrawal waiting". If refused, it shows the manager's reason.
- The balance stays as it is. The birthday and wedding anniversary days off show below it with their dates.

### 4.4 Add a person
- Three steps: **Work**, **Personal**, **Role and access**. Going back keeps what was typed.
- Each step is checked before the next one opens. Errors show beside the field.
- Personal has a new optional **wedding anniversary** date, with the same calendar. It is also on My profile, so employees can add it.
- Roles are cards, highest first, each with a line on what it can do. Super admins also see the roles they created.
- The calendar, blood group buttons and greyed-out role access stay.
- Editing an existing person keeps everything on one page, because people usually change a single field.

### 4.5 People list (IAM Permissions)
One table across the whole page, from the highest user type to the lowest. The list of levels on the left goes.

| Now | Planned |
|---|---|
| List of levels on the left, with counts and stepped lines | Removed. The table uses the full width |
| A coloured band, side bar, square and description for each level | A small plain heading row with the count, such as "Admins (2)" |
| Empty strips between the groups | One thin line |
| Name and email on two lines | Name only. The email is on the person's page, and search still finds it |
| Rows 58 px high | Rows 48 px high, so more people fit on the screen |
| Search on a line of its own | Search beside "Add a person" |

The coloured initials become the only colour in the table. They already show the user type across the whole site.

```text
People                                  [ Search name, email, team or role ]  [ + Add a person ]

Name                      Job title                              Team
------------------------------------------------------------------------------------------------
Super admins (1)
AS  Aditi Sharma          Managing Director                      People and Operations
------------------------------------------------------------------------------------------------
Admins (2)
NK  Neha Kapoor           Director of Delivery and Strategy      Governance Practice
RM  Rohan Mehta           Director of Operations                 People and Operations
------------------------------------------------------------------------------------------------
HR (1)
PN  Priya Nair            HR Manager                             People and Operations
------------------------------------------------------------------------------------------------
Managers (2)
AR  Arjun Rao             Governance Practice Manager            Governance Practice
KI  Kavya Iyer            Strategy Manager                       Campaigns and Design
------------------------------------------------------------------------------------------------
Employees (5)
AD  Ananya Das            Senior Associate                       Governance Practice
...
```

- **Order:** super admins, admins, HR, roles created in Settings, managers, employees. Names are alphabetical within each.
- **Finding one type:** searching for "HR" or "manager" also finds people by role, which replaces choosing a level.
- "No access" still marks accounts that are switched off.
- On a phone, the job title moves under the name and the team is hidden.

### 4.6 Team tree (Departments and teams)
Choosing a team opens its page with everyone in it as a tree. Edit stays a separate button. The rules are in
[PEOPLE_API.md](PEOPLE_API.md#team-tree).

```text
<- Teams
Governance Practice                                   Delivery        [ Edit ]

                  Aditi Sharma   (Super admin)
                            |
              +-------------+-------------+
         Arjun Rao   (Manager)       Neha Kapoor
         Reports to Neha Kapoor      Director of Delivery
              |
              +-------------+-------------+
         Ananya Das                  Kabir Bose
         Senior Associate            Associate
```

- **Order:** a super admin, the team's manager, and then everyone else by reporting line. The backend decides it.
- **Someone the manager reports to:** between the super admin and the manager, if they are in this team.
- **Own manager in another team:** the card says "Reports to ...". That person still approves their leave.
- **No manager yet:** an old team without one shows an empty place with "Choose a manager".
- **Smaller teams inside this one:** listed below the tree as links.
- **Large teams:** a branch can be closed, and shows how many people are in it.
- Choosing a person opens their page, if the viewer may open it. People who have left are not shown.
- On a phone, and for screen readers, the tree is an indented list.

### 4.7 Settings (IAM Permissions)
A new item after Teams, only for super admins.

- **Roles:** a list with each role's name, what it is for, and how many people have it. Employee, HR, Admin and Super admin are
  marked as built in. Their access can be changed, except for Super admin, but not their name.
- **Create a role:** a name, a short description, and its access as switches in the same groups as today (Recruitment, HRMS,
  General). It can start empty or as a copy of Employee, HR or Admin.
- **Change a role:** before saving, it shows what is added, what is removed and how many people it affects.
- **Create a user:** a button that opens the same Add a person page. The one on the People page stays.

### 4.8 ATS settings
The Leave box moves to Config & holidays, and the page name changes from "Hiring and leave" to "Hiring". The numbers are
then edited in one place only.

## 5. How it works

### 5.1 Withdrawing leave

| Leave is | What happens |
|---|---|
| Waiting for approval | Withdrawn at once, as today. The approver is now told |
| Approved, not started | The employee asks with a reason, and the approver decides |
| Approved, started or over | Only `leave.manage` can take it back, as today, and never for themselves |
| Birthday or anniversary | Only `leave.manage` can take it back, as today for birthdays |

```mermaid
flowchart TD
    A[Employee asks to withdraw approved leave] --> B[Leave stays approved<br/>Withdrawal waiting]
    B --> C{Approver decides}
    B -->|2 working days, or approver away| D[HR can decide too]
    D --> C
    C -->|Approve| E[Leave withdrawn<br/>Days returned once]
    C -->|Refuse, with a reason| F[Leave stands]
    F -->|Before it starts| A
```

- Until the decision, the leave still counts as approved in balances and the calendar.
- Only one withdrawal can wait for a request at a time. After a refusal, the employee can ask again.
- If the leave starts before a decision, the withdrawal can still be decided. The approver confirms whether the person
  worked. Approving returns all the days.
- Nobody decides their own withdrawal.
- If the employee's manager changes, waiting withdrawals move to the new approver, like leave requests.

### 5.2 Messages

Each goes to the portal, email and Slack. Messages never contain reasons or notes.

| Event | Who is told | Now |
|---|---|---|
| Leave requested | Approver, copied people | Exists |
| Leave approved or rejected | Employee, copied people | Exists |
| Waiting request withdrawn | Employee, copied people, **approver** | The approver is not told |
| **Withdrawal requested** | Approver | New |
| **Withdrawal approved** | Employee, copied people | New |
| **Withdrawal refused** | Employee | New |
| **Withdrawal moved to HR** | HR, approver, employee | New |
| Leave taken back by HR | Employee, copied people, **approver** | The approver is not told |
| Birthday or anniversary day credited | Employee | Birthday exists; anniversary new |
| **Birthday or anniversary skipped because of existing leave** | HR | New |
| **Days credited or removed by HR** | Employee | New |

Email leaves only where `SMTP_HOST` is set. Without it, messages wait in `email_outbox`. See [MESSAGES.md](MESSAGES.md).

### 5.3 Leave types

| Type | Days | Carries over | How it is given | Uses the 28 days |
|---|---|---|---|---|
| Leave | 7 each quarter, both can be changed | Up to 14 | Automatic, on the first day of the period | Yes |
| Birthday | 1 a year, if it is a working day | No | Automatic, on the day | No |
| Wedding anniversary | 1 a year, if it is a working day | No | Automatic, on the day | No |

**Rules for birthday and wedding anniversary days**
- Only people with the date on record get the day. Without a wedding date there is no anniversary day.
- A daily job credits the days still to come this year, so new joiners and newly added dates are picked up. It is safe to repeat.
- The day off is only on the date itself. On a weekend or holiday there is none that year, and HR cannot credit it on another day.
- If the person already has approved or waiting leave on that date, the job skips it and tells HR, who can sort it out by hand.
- If both dates are the same, it is one day off.
- The first anniversary is one year after the wedding. 29 February counts as 28 February in other years.
- If the date had already passed when it was added, HR decides whether to credit it by hand.
- Employees see their own day. Managers see their team's and HR sees everyone's, never the year. Teammates do not see the day off in the calendar.
- On the dashboard everyone sees everyone's birthdays and anniversaries of the next 30 days, never the year.
- Each day is given once a year, even if the date on the profile changes. If a date or holiday changes later, the credited day does not move by itself. HR takes it back and credits it again.

**Changing the policy**
- New numbers apply from the next credit or year end. Days already credited stay.
- Days can be whole or half, such as 2.5 a month, and at most 10 for each month that a credit covers.
- A new schedule starts on the next day that begins a period of both schedules. Quarterly to monthly, chosen in February, starts on
  1 April, because the days for the quarter already cover March. Until then the old schedule goes on, and the screen shows the date.
- Nobody gets two credits for the same time, whatever the schedule was.
- A team's own number of days is given on the company's schedule. The schedule cannot change while a team has its own number.

### 5.4 Roles created by a super admin

**Rules**
- A role is a name with a set of permissions. Someone with it has those permissions and otherwise counts as an employee.
- Changing a role changes everyone who has it. Additional access given to one person stays.
- Only super admins give these roles to people or take them away. Otherwise, HR could give someone more access than HR has.
- Nobody changes their own role, as today.
- A role that people still have cannot be deleted. They get another role first.
- Every change is recorded with who made it.

**What a new role cannot include**

| Access | Why |
|---|---|
| Creating roles, giving additional access, leave visibility, and other super admin actions | The code checks for a super admin, not a permission. Keeping it so means no role can make itself stronger |
| Opening admins' and super admins' accounts | Same rule as for HR today |
| Logging screening calls (`calls.log`) | Only HR may hold it today |

The page warns when a role includes `leave.manage`, because its people could then change the leave policy and balances.

**How it is stored:** the backend checks the four role names in about 30 places. `users.role` therefore stays as it is, and people with
a created role have `employee` there, plus a link to their role. Existing checks then give them the least access instead of failing.

## 6. Backend changes

### Database
Current migrations end at `0018`. If another branch takes these numbers first, renumber them.

| Migration | Change |
|---|---|
| `0019_leave_access` | Adds `leave.view` and `holidays.manage` with default roles `admin`, `hr` and `super_admin`, and gives them to existing accounts with those roles. `leave_entries_read` and a balances function allow `leave.view` |
| `0020_leave_withdrawals` | New table `leave_withdrawals`: `request_id`, `reason`, `status` (`pending`, `approved`, `rejected`), `approver_id`, `escalated_at`, `requested_at`, `decided_by`, `decided_at`, `decision_note`. A unique index allows one waiting withdrawal for each request |
| `0021_wedding_anniversary` | `employees` gets the wedding date, encrypted like the birth date. `leave_type` also allows `anniversary`, with the same checks, once-a-year index and access rules as `birthday`. The birthday function for the calendar returns both |
| `0022_documents_with_request` | Documents are accepted only in the transaction that sends the request |
| `0023_leave_schedule` | `leave_days_per_quarter` becomes `leave_days`, with half days. New `leave_every`, and `leave_next_*` for a schedule that has not started. Credits can be for a month, quarter, half year or year |
| `0024_leave_request_access` | `leave.manage` is split: `leave.requests` sees requests, `leave.approve` decides them. Whoever had `leave.manage` gets all three |
| `0025_custom_roles` | New tables `roles` and `role_permissions`, and `users.custom_role_id`, allowed only when `users.role` is `employee` |

Points that are easy to miss:
- **Access rules for refunds:** `leave_entries_append` lets employees record the refund for their own withdrawn leave. That
  must go, or the approval could be bypassed. The approver of the withdrawal needs the right instead.
- **Refund only once:** the unique index on `leave_entries.reversal_of` already ensures this.
- **Balances are not touched.** Birthday and anniversary days never have entries in `leave_entries`, so no balance changes.
- **The wedding date is private,** because it shows that someone is married. It follows every rule for the birth date: encrypted, never
  in the audit trail or messages, and visible only to the person and people who manage accounts.
- **Holding a permission stays in `user_permissions`.** Roles only decide what is written there, so existing permission checks and
  database rules keep working.
- `deployment/sql/grants.sql` needs the new tables, functions and job rules.
- Each migration needs a down script that refuses to run if it would lose data.

### API (under `/api/v1/hrms`)

| Endpoint | Change |
|---|---|
| `POST /leave/requests/{id}/withdrawals` | New. The applicant asks, with a reason |
| `POST /leave/withdrawals/{id}/approve` and `/reject` | New. A note is required to reject |
| `POST /leave/requests/{id}/cancel` | An applicant can no longer use it for approved leave |
| `GET /leave/approvals` | Also lists waiting withdrawals |
| `POST /leave/approvals/{id}/accept-from-email` | New. The Accept button in emails |
| `GET /leave/requests`, details and calendar | Add the latest withdrawal and its status |
| `GET /leave/balances` | New. Everyone's balances in one call, for `leave.view` |
| `GET /leave/balance`, `GET /leave/ledger` | Allow `leave.view`. The balance adds the anniversary day |
| `POST /leave/ledger/corrections` | Tells the employee |
| `POST /leave/birthdays` | Also credits an anniversary, for exceptions |
| `PATCH /leave/settings` | Allow `leave.manage` for the leave numbers. Visibility rules stay with super admins |
| `POST`, `PATCH`, `DELETE /holidays` | Need `holidays.manage` instead of `leave.manage`. Refuse new dates outside this year and next |

Under `/api/v1/people`:

| Endpoint | Change |
|---|---|
| `GET`, `POST /roles/`, `PATCH`, `DELETE /roles/{id}/` | New, for super admins |
| `POST /users/`, `PATCH /users/{id}/` | Accept a created role, from super admins only |
| `GET /users/`, `GET /users/{id}/` | Add the created role's name |
| Employee endpoints and `employees/me` | Add the wedding date |
| `PATCH /roles/built-in/{role}/` | New, for super admins |
| `GET /teams/{id}/tree/` | New |

### Services and jobs

| File | Change |
|---|---|
| `apps/hrms/services/withdrawals.py` | New: ask, approve, reject |
| `apps/hrms/services/requests.py` | Move the refund into a function both flows use |
| `apps/hrms/services/escalation.py`, `reassignment.py` | Include withdrawals |
| `apps/hrms/services/notifications.py` | New messages. Their `dedupe_key` must contain the withdrawal's ID, or a second request after a refusal would send nothing |
| `apps/hrms/services/holidays.py` | New permission and the two-year limit |
| `apps/hrms/management/commands/credit_special_days.py` | New: birthday and wedding anniversary days |
| `deployment/server/jobs.py` | Run it daily |
| `apps/people/services/team_settings.py` | Split leave numbers from visibility rules |
| `apps/people/services/roles.py` | New: create, change and delete roles |
| `apps/common/services/accounts.py` | `apply_role_access` also handles created roles |
| `apps/common/security/fields.py` | Encrypt the wedding date |

## 7. Frontend changes

| File in `src/` | Change |
|---|---|
| `shared/lib/navigation.ts`, `shared/lib/access.ts` | Two menu items, the new permissions, created roles, fewer My team views |
| `features/hrms/team-leave.tsx`, `leave-table.tsx` | Table first, waiting items at the top, filters, no cards |
| `features/hrms/leave-page.tsx` | Remove the Everyone, Balances and Holidays views |
| `features/hrms/config-page.tsx`, `policy-view.tsx` | New |
| `features/hrms/holidays-view.tsx`, `balances-view.tsx` | Year switch; table of everyone |
| `features/hrms/leave-row.tsx`, `leave-detail.tsx`, `leave-decide.tsx` | Ask to withdraw, and decide it |
| `features/people/person-page.tsx` | Three steps for a new person, wedding date, created roles |
| `features/people/team-page.tsx`, `team-tree.tsx` | New |
| `features/people/teams-page.tsx` | Teams become links |
| `features/people/roles-page.tsx`, `role-page.tsx` | New |
| `features/settings/my-profile-page.tsx` | Wedding date |
| `features/people/people-page.tsx`, `app/styles/people.css` | Quieter People list |
| `features/recruitment/settings-view.tsx` | Remove the Leave box |
| `shared/api/leave.ts` | New calls and types |

## 8. Added, changed and deleted

| Added | Changed | Deleted |
|---|---|---|
| Config & holidays page | My team opens on the table | "Waiting for your approval" cards |
| Leave policy table with the three leave types | Balances list everyone | Everyone, Balances and Holidays tabs in My team |
| Wedding anniversary leave, and the date on profiles | HR can change leave numbers | Leave box in ATS settings |
| Automatic birthday and anniversary days | Holidays limited to two years, and admins can change them | Crediting birthdays by hand as the normal way |
| Withdrawal approval and messages | Add a person has three steps, and the People list is simpler | Employees withdrawing approved leave without approval |
| `leave.view` for admins | Approvers are told about withdrawals | List of levels, coloured bands, descriptions and emails in the People list |
| Settings with roles made by a super admin | Teams open a page of their own | |
| Tree of the people in a team | | |

No leave records, balances or holidays are deleted.

## 9. Order of work

| Step | Work | Finished when |
|---|---|---|
| 1 | My team, Config & holidays with Holidays and Balances, `0019` | An admin can change holidays, but the API refuses their changes to balances and the policy |
| 2 | Withdrawals, `0020` | The whole flow works in the browser, and each message in 5.2 is in `email_outbox` |
| 3 | Leave policy, birthday and wedding anniversary days, `0021` | The job gives each day once, and balances are the same before and after |
| 4 | People list, Add a person and team tree | You approve the screens, and a person can be added using only the keyboard |
| 5 | Settings and roles, `0024` and `0025` | Someone with a new role can do exactly what it includes, on screen and through the API |
| 6 | Documents, full tests, rebuild | Both test suites and the browser checks pass |

Back up the local database before steps 1, 2, 3 and 5. Backend and frontend must be released together from step 2, because the current
frontend withdraws approved leave with the old call. Committing and deploying need separate approval.

## 10. Tests

- **Access:** every new endpoint as each role, including HR on their own balance, withdrawal and policy.
- **Withdrawals:** approve, refuse, ask again, two decisions at once, leave that has started, a new manager, moving to HR, and
  the refund happening exactly once.
- **Bypass:** an employee cannot record a refund or cancel approved leave directly, also not at database level.
- **Messages:** the right people for each event, no reasons in the text, no duplicates, and a second withdrawal sends again.
- **Special days:** no day off on a weekend or holiday, existing leave, 29 February, birthday and anniversary on the same date, joining this
  year, no date on record, a date changed after the day was given, and running the job twice.
- **Roles:** each permission on its own, changing a role that people have, additional access staying, deleting a role in use, HR trying
  to give a created role, and a role with `people.manage` trying to reach admins.
- **Team tree:** a lead who is not on top, a manager or lead from another team, an empty team, one person, and 50 people.
- **Migrations:** up and down on a copy with data, comparing every balance.
- **Schedules:** each one gives its days once, changing between them, and going back before the start.
- **Screens:** desktop as employee, manager, HR, admin and super admin.

## 11. Documents to update

[LEAVE_API.md](LEAVE_API.md), [LEAVE_DECISIONS.md](LEAVE_DECISIONS.md),
[LEAVE_PENDING_CONFIRMATION.md](LEAVE_PENDING_CONFIRMATION.md) (item 5, withdrawing approved leave),
[PEOPLE_API.md](PEOPLE_API.md) (roles, wedding date, and who changes leave numbers) and
[DATA_PROTECTION.md](DATA_PROTECTION.md) (wedding date).

This plan replaces two earlier decisions: that employees can withdraw approved leave themselves, and that HR credits every
birthday by hand.

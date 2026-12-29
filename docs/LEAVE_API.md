# Leave management API: endpoint locations

Where each of the 27 leave endpoints is defined, which code runs behind it, who may call it
and what it accepts. Written for backend and frontend developers working on Leave.

Checked on 29 December 2026. Line links move as code changes; if one
is off, search for the function name.

## How a request reaches the code

All paths in this document start with `/api/v1/hrms`.

| Step | Location | What it does |
|---|---|---|
| 1 | [config/urls.py:18](../config/urls.py#L18) | Mounts the API at `/api/v1/` |
| 2 | [apps/core/api/urls.py:20](../apps/core/api/urls.py#L20) | Adds the leave router at `/hrms` |
| 3 | [apps/hrms/api/routes.py](../apps/hrms/api/routes.py) | Defines every leave endpoint |
| 4 | [apps/hrms/api/schemas.py](../apps/hrms/api/schemas.py) | Validates request and response bodies |
| 5 | [apps/hrms/services/](../apps/hrms/services/) | Applies permissions and business rules |
| 6 | [apps/hrms/queries/](../apps/hrms/queries/) | Runs the SQL |

Example: `POST /api/v1/hrms/leave/requests` runs `submit_leave_request` in `routes.py`, then
`submit_leave_request` in `services/requests.py`, then `insert_leave_request` in `queries/requests.py`.

## Calling the API

- **Sign-in:** every endpoint needs a Google session cookie. Without one it returns 401.
  See [GOOGLE_AUTH.md](GOOGLE_AUTH.md). Access ends the day after the last working day in `left_on`.
- **CSRF:** `POST`, `PATCH` and `DELETE` also need the CSRF cookie and an `X-CSRFToken` header.
  Get a token from `GET /accounts/csrf/`.
- **No trailing slash:** leave paths do not end in `/`, unlike the people endpoints.
- **Interactive docs:** `/api/v1/docs` on a running server.

"HR" below means any user with the `leave.manage` permission, whatever their role.
"Employee" means a signed-in user who has an employee record.

## Overview

| Method and path | Route | Service | Access |
|---|---|---|---|
| `GET /leave/settings` | [get_leave_settings:61](../apps/hrms/api/routes.py#L61) | None; calls [queries/settings.py:16](../apps/hrms/queries/settings.py#L16) | Any signed-in user |
| `PATCH /leave/settings` | [update_leave_settings:66](../apps/hrms/api/routes.py#L66) | [team_settings.py:26](../apps/people/services/team_settings.py#L26) | Super admin |
| `GET /leave/dashboard` | [get_leave_dashboard:72](../apps/hrms/api/routes.py#L72) | Combines the ledger, requests and holidays services | Employee, own data |
| `GET /leave/balance` | [get_leave_balance:93](../apps/hrms/api/routes.py#L93) | [ledger.py:80](../apps/hrms/services/ledger.py#L80) | Own balance; HR for anyone |
| `POST /leave/calculate-days` | [calculate_leave_days:98](../apps/hrms/api/routes.py#L98) | [calendar.py:21](../apps/hrms/services/calendar.py#L21) | Any signed-in user |

- `settings` returns the company's numbers. `balance` uses the employee's own team, which may have different ones.
  `PATCH` changes the company's numbers, the same ones as `PATCH /api/v1/people/team-settings/`.
- `balance` takes an optional `employee_id` query parameter. It and `dashboard` include `birthday_leave`: `status`
  (`credited`, `not_credited` or `no_date_of_birth`) and `day`, this year's birthday or `null`.
- `total_taken` leaves out approved leave that was withdrawn later.
- `calculate-days` takes `from_day` and `to_day` in the body. It returns working days and lists the
  weekends, holidays and the employee's own credited birthday it excluded. It saves nothing. The range can be at most 366 days.

## Leave requests

| Method and path | Route | Service | Access |
|---|---|---|---|
| `GET /leave/requests` | [list_leave_requests:105](../apps/hrms/api/routes.py#L105) | [requests.py:144](../apps/hrms/services/requests.py#L144) | Own requests; HR for `scope=all` |
| `POST /leave/requests` | [submit_leave_request:128](../apps/hrms/api/routes.py#L128) | [requests.py:48](../apps/hrms/services/requests.py#L48) | Active employee |
| `GET /leave/requests/{request_id}` | [get_leave_request_detail:140](../apps/hrms/api/routes.py#L140) | [requests.py:187](../apps/hrms/services/requests.py#L187) | Applicant, assigned approver, CC recipient or HR |
| `POST /leave/requests/{request_id}/cancel` | [cancel_leave_request:145](../apps/hrms/api/routes.py#L145) | [requests.py:210](../apps/hrms/services/requests.py#L210) | Applicant or HR |
| `POST /leave/birthdays` | [credit_birthday_leave:151](../apps/hrms/api/routes.py#L151) | [requests.py:296](../apps/hrms/services/requests.py#L296) | HR, never for themselves |

- **List filters:** `scope` (`mine` or `all`), `status`, `leave_type`, `from_day`, `to_day`, `limit`, `offset`.
  Credited birthdays are left out unless you ask for `leave_type=birthday`.
- **Submit** returns 201. The backend chooses the approver and calculates the days. Example body:

  ```json
  {
    "leave_type": "leave",
    "from_day": "2027-01-11",
    "to_day": "2027-01-12",
    "reason": "Family event",
    "cc_employee_ids": []
  }
  ```

- **Submit errors:** 409 if the dates overlap another request; 422 if the balance is too low.
- **Birthday leave** cannot be requested. See [Birthday leave](#birthday-leave).
- **Limits:** `reason` and notes up to 1,000 characters, 10 CC recipients, 366 days.
- **Detail for CC recipients** has `leave_type`, `reason` and `decision_note` as `null` and an empty `history`.
- **Cancel** takes an optional `note`. Applicants, including HR, can cancel approved leave only before it starts.
  Cancelling approved leave returns the days to the balance.

### Birthday leave

HR credits it with `POST /leave/birthdays` and `{"employee_id": "…", "year": 2027}`. `year` is this year or the next, and
this year if left out. It returns 201 with the approved leave.

- The day off is the exact birthday; 28 February for someone born on 29 February. The balance does not change.
- The employee is notified, and all staff see the day in the calendar, never the year of birth.
- Leave across a credited birthday does not count that day.
- Only another HR person can take it back, with the normal cancel endpoint.

| Status | Reason |
|---|---|
| 400 | Another year |
| 403 | No `leave.manage`, or their own birthday |
| 404 | No such employee |
| 409 | Already credited for that year, or the employee has leave that day |
| 422 | No date of birth, a weekend or holiday, or not employed on that day |

## Approvals

| Method and path | Route | Service | Access |
|---|---|---|---|
| `GET /leave/approvals` | [list_leave_approvals:157](../apps/hrms/api/routes.py#L157) | [approvals.py:33](../apps/hrms/services/approvals.py#L33) | Assigned approver; HR also sees escalated requests |
| `GET /leave/approvals/{request_id}` | [get_leave_approval_detail:169](../apps/hrms/api/routes.py#L169) | [approvals.py:64](../apps/hrms/services/approvals.py#L64) | Assigned approver or HR |
| `POST /leave/approvals/{request_id}/approve` | [approve_leave_request:174](../apps/hrms/api/routes.py#L174) | [approvals.py:83](../apps/hrms/services/approvals.py#L83) | Assigned approver; HR if escalated or the approver is inactive |
| `POST /leave/approvals/{request_id}/reject` | [reject_leave_request:182](../apps/hrms/api/routes.py#L182) | [approvals.py:170](../apps/hrms/services/approvals.py#L170) | Same as approve |

- The list shows `pending` requests by default. It accepts `status`, `limit` and `offset`.
- `decision_note` is optional when approving and required when rejecting.
- Nobody can approve or reject their own leave, including HR.
- When an employee gets a new manager or department head, their pending requests move to that person, who is
  notified. The earlier manager can no longer open or decide them. Decided requests do not change.
- Deciding a request that is no longer pending returns 409. Approving without enough balance returns 422.

The decision rules are in [leave_rules.py:267](../apps/hrms/services/leave_rules.py#L267)
(`can_decide_request`) and [leave_rules.py:286](../apps/hrms/services/leave_rules.py#L286) (`can_cancel_request`).

## Ledger

| Method and path | Route | Service | Access |
|---|---|---|---|
| `GET /leave/ledger` | [list_leave_ledger:189](../apps/hrms/api/routes.py#L189) | [ledger.py:104](../apps/hrms/services/ledger.py#L104) | Own ledger; HR for anyone |
| `POST /leave/ledger/corrections` | [create_leave_correction:208](../apps/hrms/api/routes.py#L208) | [ledger.py:131](../apps/hrms/services/ledger.py#L131) | HR |

- **List filters:** `employee_id`, `year`, `kind`, `limit`, `offset`. `kind` is `quarter_credit`,
  `leave_taken`, `year_end_expiry` or `correction`.
- **Corrections** return 201. The body needs `employee_id`, a non-zero `days` and a `note`; `request_id`
  is optional and must belong to the same employee. `days` is from -60 to 60. HR cannot correct their own
  balance; another HR person must do it. Entries cannot be edited or deleted, so fix a mistake with another correction.

## Calendar and holidays

| Method and path | Route | Service | Access |
|---|---|---|---|
| `GET /leave/calendar` | [get_leave_calendar:220](../apps/hrms/api/routes.py#L220) | [calendar.py:47](../apps/hrms/services/calendar.py#L47) | Own leave and what the [team rules](#who-sees-whose-leave) allow; HR sees everyone |
| `GET /leave/team-today` | [get_team_today:232](../apps/hrms/api/routes.py#L232) | [calendar.py:77](../apps/hrms/services/calendar.py#L77) | Same rules as the calendar |
| `GET /holidays` | [list_holidays:237](../apps/hrms/api/routes.py#L237) | [holidays.py:17](../apps/hrms/services/holidays.py#L17) | Any signed-in user |
| `POST /holidays` | [create_holiday:247](../apps/hrms/api/routes.py#L247) | [holidays.py:24](../apps/hrms/services/holidays.py#L24) | HR |
| `PATCH /holidays/{holiday_id}` | [update_holiday:253](../apps/hrms/api/routes.py#L253) | [holidays.py:46](../apps/hrms/services/holidays.py#L46) | HR |
| `DELETE /holidays/{holiday_id}` | [delete_holiday:260](../apps/hrms/api/routes.py#L260) | [holidays.py:75](../apps/hrms/services/holidays.py#L75) | HR |

- The calendar requires `from_day` and `to_day`, at most 366 days apart; `team_id` is optional. It never
  returns reasons.
- Each calendar item has `access`: `own`, `teammate`, `manager` or `hr`. `leave_type` and `days` are
  `null` when the viewer may not see them. If they may only know who is away today, `from_day` and `to_day` are both today.
- `birthdays` lists credited birthdays of all staff: `employee_id`, `employee_name` and `day`. They are not in `leaves`.
- `team-today` returns `day` and `people`: the viewer's team and the people they manage. `away` is true during
  approved leave. `returns_on` is the next working day without leave, or `null` if the dates are hidden. HR can pass
  `team_id` to see any team. People whose leave the viewer may not see are left out, so do not show them as present.
- The holiday list accepts `year`, `from_day` and `to_day`.
- Creating a holiday returns 201 and deleting returns 204. A duplicate date returns 409.
- `PATCH` needs both `day` and `name`, even if only one changes.
- Changing holidays does not recalculate existing leave requests.

### Who sees whose leave

A super admin sets two rules for the company, and can replace them for a team
([endpoints](PEOPLE_API.md#leave-rules-and-numbers)). The rule of the team of the **person shown** applies.

| `member_leave_view` | What teammates see |
|---|---|
| `none` | Nothing |
| `today` | Who is away today, without the real dates |
| `dates` (starting value) | Approved leave: name and dates |
| `details` | Also the leave type and pending requests |

| `manager_leave_scope` | Whose leave a manager sees, in full |
|---|---|
| `reports` | Direct reports |
| `team` (starting value) | Direct reports and the team they manage |
| `team_and_below` | Also the teams below it |

Teammates never see reasons, leave that has ended, or people who have left. Child teams are not teammates and have
their own rules. Seeing leave never allows deciding it. The rules are applied inside the database by
`app_leave_access` and `app_visible_leave`, in
[0013_team_settings.sql](../apps/common/db/schema/0013_team_settings.sql) and
[0014_birthday_credit.sql](../apps/common/db/schema/0014_birthday_credit.sql).

## Notifications

| Method and path | Route | Service | Access |
|---|---|---|---|
| `GET /notifications` | [list_notifications:266](../apps/hrms/api/routes.py#L266) | [notifications.py:254](../apps/hrms/services/notifications.py#L254) | Own notifications |
| `POST /notifications/{notification_id}/read` | [mark_notification_read:278](../apps/hrms/api/routes.py#L278) | [notifications.py:270](../apps/hrms/services/notifications.py#L270) | Own notifications |

The list accepts `unread_only`, `limit` and `offset`.

**Overlap:** the recruitment merge added shared endpoints at `GET /api/v1/notifications/` and
`POST /api/v1/notifications/{notification_id}/read/`, in [apps/core/api/routes.py](../apps/core/api/routes.py).
Their paths, filters and response shapes differ from these. The frontend uses the shared pair.

## Jobs

| Method and path | Route | Service | Access |
|---|---|---|---|
| `POST /leave/jobs/quarterly-credits` | [trigger_quarterly_credits:285](../apps/hrms/api/routes.py#L285) | [accrual.py:39](../apps/hrms/services/accrual.py#L39) | HR |
| `POST /leave/jobs/year-end` | [trigger_year_end:296](../apps/hrms/api/routes.py#L296) | [accrual.py:106](../apps/hrms/services/accrual.py#L106), or [:179](../apps/hrms/services/accrual.py#L179) with `with_q1` | HR |
| `POST /leave/jobs/escalate` | [trigger_escalation:329](../apps/hrms/api/routes.py#L329) | [escalation.py:35](../apps/hrms/services/escalation.py#L35) | HR |

- `quarterly-credits` takes `{"period": "2027-Q1"}`. The quarter must have started within the last year.
- `year-end` takes `{"year": 2026, "with_q1": true}`. `with_q1` also credits the next year's first quarter.
  The year must have ended.
- `escalate` takes no body. It also moves pending requests left with an earlier manager.

These affect all eligible employees or pending requests. Scheduled runs use the commands in
[apps/hrms/management/commands/](../apps/hrms/management/commands/), described in the
[HRMS README](../apps/hrms/README.md).

## Common responses

| Status | Meaning |
|---|---|
| 400 | A value breaks a rule, such as an end date before the start date |
| 401 | Not signed in, or the session is no longer valid |
| 403 | Not allowed, no employee record, or a missing CSRF token |
| 404 | The record does not exist |
| 409 | Conflict: overlapping dates, a duplicate holiday, or a request already decided |
| 422 | Wrong body format, a value outside its limits, not enough balance, or no approver available |

Lists return a plain array with no total count. Where `limit` is accepted it defaults to 50, with a maximum of 200.

## Tests

[apps/hrms/tests/test_api.py](../apps/hrms/tests/test_api.py) covers the main HTTP workflow.
[apps/hrms/tests/test_protections.py](../apps/hrms/tests/test_protections.py) covers permissions, private
reasons, limits and manager changes. [test_leave_types.py](../apps/hrms/tests/test_leave_types.py) covers birthday leave
and [test_team_visibility.py](../apps/hrms/tests/test_team_visibility.py) covers the team rules.

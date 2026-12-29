# Leave management API: endpoint locations

Where each of the 25 leave endpoints is defined, which code runs behind it, who may call it
and what it accepts. Written for backend and frontend developers working on Leave.

Checked on 29 December 2026. Line links move as code changes; if one
is off, search for the function name.

## How a request reaches the code

All paths in this document start with `/api/v1/hrms`.

| Step | Location | What it does |
|---|---|---|
| 1 | [config/urls.py:14](../config/urls.py#L14) | Mounts the API at `/api/v1/` |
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
| `GET /leave/settings` | [get_leave_settings:58](../apps/hrms/api/routes.py#L58) | None; calls [queries/settings.py:16](../apps/hrms/queries/settings.py#L16) | Any signed-in user |
| `GET /leave/dashboard` | [get_leave_dashboard:63](../apps/hrms/api/routes.py#L63) | Combines the ledger, requests and holidays services | Employee, own data |
| `GET /leave/balance` | [get_leave_balance:84](../apps/hrms/api/routes.py#L84) | [ledger.py:82](../apps/hrms/services/ledger.py#L82) | Own balance; HR for anyone |
| `POST /leave/calculate-days` | [calculate_leave_days:89](../apps/hrms/api/routes.py#L89) | [calendar.py:19](../apps/hrms/services/calendar.py#L19) | Any signed-in user |

- `settings` returns the company's numbers. `balance` uses the employee's own team, which may have different ones.
- `balance` takes an optional `employee_id` query parameter. It and `dashboard` include `birthday_leave`:
  `available`, `month` (1 to 12, or `null`) and `status` (`not_used`, `pending`, `approved` or `no_date_of_birth`).
- `calculate-days` takes `from_day` and `to_day` in the body. It returns working days and lists the
  weekends and holidays it excluded. It saves nothing. The range can be at most 366 days.

## Leave requests

| Method and path | Route | Service | Access |
|---|---|---|---|
| `GET /leave/requests` | [list_leave_requests:96](../apps/hrms/api/routes.py#L96) | [requests.py:160](../apps/hrms/services/requests.py#L160) | Own requests; HR for `scope=all` |
| `POST /leave/requests` | [submit_leave_request:119](../apps/hrms/api/routes.py#L119) | [requests.py:61](../apps/hrms/services/requests.py#L61) | Active employee |
| `GET /leave/requests/{request_id}` | [get_leave_request_detail:132](../apps/hrms/api/routes.py#L132) | [requests.py:203](../apps/hrms/services/requests.py#L203) | Applicant, assigned approver, CC recipient or HR |
| `POST /leave/requests/{request_id}/cancel` | [cancel_leave_request:137](../apps/hrms/api/routes.py#L137) | [requests.py:227](../apps/hrms/services/requests.py#L227) | Applicant or HR |

- **List filters:** `scope` (`mine` or `all`), `status`, `leave_type`, `from_day`, `to_day`, `limit`, `offset`.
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
- **`leave_type`** is `leave` (the default) or `birthday`. Birthday leave is one working day a year, in the month of the
  employee's birthday. It does not use the balance, needs approval like other leave, and `reason` is optional.
  Errors: 400 for more than one day, 409 if this year's day is already used or waiting, 422 for another month or when
  HR has not recorded a date of birth.
- **Limits:** `reason` and notes up to 1,000 characters, 10 CC recipients, 366 days.
- **Detail for CC recipients** has `leave_type`, `reason` and `decision_note` as `null` and an empty `history`.
- **Cancel** takes an optional `note`. Applicants, including HR, can cancel approved leave only before it starts.
  Cancelling approved leave returns the days to the balance.

## Approvals

| Method and path | Route | Service | Access |
|---|---|---|---|
| `GET /leave/approvals` | [list_leave_approvals:143](../apps/hrms/api/routes.py#L143) | [approvals.py:34](../apps/hrms/services/approvals.py#L34) | Assigned approver; HR also sees escalated requests |
| `GET /leave/approvals/{request_id}` | [get_leave_approval_detail:155](../apps/hrms/api/routes.py#L155) | [approvals.py:65](../apps/hrms/services/approvals.py#L65) | Assigned approver or HR |
| `POST /leave/approvals/{request_id}/approve` | [approve_leave_request:160](../apps/hrms/api/routes.py#L160) | [approvals.py:84](../apps/hrms/services/approvals.py#L84) | Assigned approver; HR if escalated or the approver is inactive |
| `POST /leave/approvals/{request_id}/reject` | [reject_leave_request:168](../apps/hrms/api/routes.py#L168) | [approvals.py:175](../apps/hrms/services/approvals.py#L175) | Same as approve |

- The list shows `pending` requests by default. It accepts `status`, `limit` and `offset`.
- `decision_note` is optional when approving and required when rejecting.
- Nobody can approve or reject their own leave, including HR.
- When an employee gets a new manager or department head, their pending requests move to that person, who is
  notified. The earlier manager can no longer open or decide them. Decided requests do not change.
- Deciding a request that is no longer pending returns 409. Approving without enough balance returns 422.

The decision rules are in [leave_rules.py:265](../apps/hrms/services/leave_rules.py#L265)
(`can_decide_request`) and [leave_rules.py:284](../apps/hrms/services/leave_rules.py#L284) (`can_cancel_request`).

## Ledger

| Method and path | Route | Service | Access |
|---|---|---|---|
| `GET /leave/ledger` | [list_leave_ledger:175](../apps/hrms/api/routes.py#L175) | [ledger.py:106](../apps/hrms/services/ledger.py#L106) | Own ledger; HR for anyone |
| `POST /leave/ledger/corrections` | [create_leave_correction:194](../apps/hrms/api/routes.py#L194) | [ledger.py:133](../apps/hrms/services/ledger.py#L133) | HR |

- **List filters:** `employee_id`, `year`, `kind`, `limit`, `offset`. `kind` is `quarter_credit`,
  `leave_taken`, `year_end_expiry` or `correction`.
- **Corrections** return 201. The body needs `employee_id`, a non-zero `days` and a `note`; `request_id`
  is optional and must belong to the same employee. `days` is from -60 to 60. HR cannot correct their own
  balance; another HR person must do it. Entries cannot be edited or deleted, so fix a mistake with another correction.

## Calendar and holidays

| Method and path | Route | Service | Access |
|---|---|---|---|
| `GET /leave/calendar` | [get_leave_calendar:206](../apps/hrms/api/routes.py#L206) | [calendar.py:45](../apps/hrms/services/calendar.py#L45) | Own leave and what the [team rules](#who-sees-whose-leave) allow; HR sees everyone |
| `GET /leave/team-today` | [get_team_today:218](../apps/hrms/api/routes.py#L218) | [calendar.py:68](../apps/hrms/services/calendar.py#L68) | Same rules as the calendar |
| `GET /holidays` | [list_holidays:223](../apps/hrms/api/routes.py#L223) | [holidays.py:17](../apps/hrms/services/holidays.py#L17) | Any signed-in user |
| `POST /holidays` | [create_holiday:233](../apps/hrms/api/routes.py#L233) | [holidays.py:24](../apps/hrms/services/holidays.py#L24) | HR |
| `PATCH /holidays/{holiday_id}` | [update_holiday:239](../apps/hrms/api/routes.py#L239) | [holidays.py:46](../apps/hrms/services/holidays.py#L46) | HR |
| `DELETE /holidays/{holiday_id}` | [delete_holiday:246](../apps/hrms/api/routes.py#L246) | [holidays.py:75](../apps/hrms/services/holidays.py#L75) | HR |

- The calendar requires `from_day` and `to_day`, at most 366 days apart; `team_id` is optional. It never
  returns reasons.
- Each calendar item has `access`: `own`, `teammate`, `manager` or `hr`. `leave_type`, `from_day`, `to_day` and `days`
  are `null` when the viewer may not see them.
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
| `today` | Who is away today, without dates |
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
[0013_team_settings.sql](../apps/common/db/schema/0013_team_settings.sql).

## Notifications

| Method and path | Route | Service | Access |
|---|---|---|---|
| `GET /notifications` | [list_notifications:252](../apps/hrms/api/routes.py#L252) | [notifications.py:241](../apps/hrms/services/notifications.py#L241) | Own notifications |
| `POST /notifications/{notification_id}/read` | [mark_notification_read:264](../apps/hrms/api/routes.py#L264) | [notifications.py:257](../apps/hrms/services/notifications.py#L257) | Own notifications |

The list accepts `unread_only`, `limit` and `offset`.

**Overlap:** the recruitment merge added shared endpoints at `GET /api/v1/notifications/` and
`POST /api/v1/notifications/{notification_id}/read/`, in [apps/core/api/routes.py](../apps/core/api/routes.py).
Their paths, filters and response shapes differ from these. Agree on one pair before the frontend
builds the inbox.

## Jobs

| Method and path | Route | Service | Access |
|---|---|---|---|
| `POST /leave/jobs/quarterly-credits` | [trigger_quarterly_credits:271](../apps/hrms/api/routes.py#L271) | [accrual.py:39](../apps/hrms/services/accrual.py#L39) | HR |
| `POST /leave/jobs/year-end` | [trigger_year_end:282](../apps/hrms/api/routes.py#L282) | [accrual.py:106](../apps/hrms/services/accrual.py#L106), or [:179](../apps/hrms/services/accrual.py#L179) with `with_q1` | HR |
| `POST /leave/jobs/escalate` | [trigger_escalation:315](../apps/hrms/api/routes.py#L315) | [escalation.py:35](../apps/hrms/services/escalation.py#L35) | HR |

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

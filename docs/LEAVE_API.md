# Leave management API: endpoint locations

Where each of the 24 leave endpoints is defined, which code runs behind it, who may call it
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
| `GET /leave/settings` | [get_leave_settings:56](../apps/hrms/api/routes.py#L56) | None; calls [queries/settings.py:6](../apps/hrms/queries/settings.py#L6) | Any signed-in user |
| `GET /leave/dashboard` | [get_leave_dashboard:61](../apps/hrms/api/routes.py#L61) | Combines the ledger, requests and holidays services | Employee, own data |
| `GET /leave/balance` | [get_leave_balance:82](../apps/hrms/api/routes.py#L82) | [ledger.py:64](../apps/hrms/services/ledger.py#L64) | Own balance; HR for anyone |
| `POST /leave/calculate-days` | [calculate_leave_days:87](../apps/hrms/api/routes.py#L87) | [calendar.py:20](../apps/hrms/services/calendar.py#L20) | Any signed-in user |

- `balance` takes an optional `employee_id` query parameter.
- `calculate-days` takes `from_day` and `to_day` in the body. It returns working days and lists the
  weekends and holidays it excluded. It saves nothing. The range can be at most 366 days.

## Leave requests

| Method and path | Route | Service | Access |
|---|---|---|---|
| `GET /leave/requests` | [list_leave_requests:94](../apps/hrms/api/routes.py#L94) | [requests.py:134](../apps/hrms/services/requests.py#L134) | Own requests; HR for `scope=all` |
| `POST /leave/requests` | [submit_leave_request:115](../apps/hrms/api/routes.py#L115) | [requests.py:35](../apps/hrms/services/requests.py#L35) | Active employee |
| `GET /leave/requests/{request_id}` | [get_leave_request_detail:127](../apps/hrms/api/routes.py#L127) | [requests.py:175](../apps/hrms/services/requests.py#L175) | Applicant, assigned approver, CC recipient or HR |
| `POST /leave/requests/{request_id}/cancel` | [cancel_leave_request:132](../apps/hrms/api/routes.py#L132) | [requests.py:198](../apps/hrms/services/requests.py#L198) | Applicant or HR |

- **List filters:** `scope` (`mine` or `all`), `status`, `from_day`, `to_day`, `limit`, `offset`.
- **Submit** returns 201. The backend chooses the approver and calculates the days. Example body:

  ```json
  {
    "from_day": "2027-01-11",
    "to_day": "2027-01-12",
    "reason": "Family event",
    "cc_employee_ids": []
  }
  ```

- **Submit errors:** 409 if the dates overlap another request; 422 if the balance is too low.
- **Limits:** `reason` and notes up to 1,000 characters, 10 CC recipients, 366 days.
- **Detail for CC recipients** has `reason` and `decision_note` as `null` and an empty `history`.
- **Cancel** takes an optional `note`. Applicants, including HR, can cancel approved leave only before it starts.
  Cancelling approved leave returns the days to the balance.

## Approvals

| Method and path | Route | Service | Access |
|---|---|---|---|
| `GET /leave/approvals` | [list_leave_approvals:138](../apps/hrms/api/routes.py#L138) | [approvals.py:33](../apps/hrms/services/approvals.py#L33) | Assigned approver; HR also sees escalated requests |
| `GET /leave/approvals/{request_id}` | [get_leave_approval_detail:150](../apps/hrms/api/routes.py#L150) | [approvals.py:64](../apps/hrms/services/approvals.py#L64) | Assigned approver or HR |
| `POST /leave/approvals/{request_id}/approve` | [approve_leave_request:155](../apps/hrms/api/routes.py#L155) | [approvals.py:83](../apps/hrms/services/approvals.py#L83) | Assigned approver; HR if escalated or the approver is inactive |
| `POST /leave/approvals/{request_id}/reject` | [reject_leave_request:163](../apps/hrms/api/routes.py#L163) | [approvals.py:170](../apps/hrms/services/approvals.py#L170) | Same as approve |

- The list shows `pending` requests by default. It accepts `status`, `limit` and `offset`.
- `decision_note` is optional when approving and required when rejecting.
- Nobody can approve or reject their own leave, including HR.
- When an employee gets a new manager or department head, their pending requests move to that person, who is
  notified. The earlier manager can no longer open or decide them. Decided requests do not change.
- Deciding a request that is no longer pending returns 409. Approving without enough balance returns 422.

The decision rules are in [leave_rules.py:260](../apps/hrms/services/leave_rules.py#L260)
(`can_decide_request`) and [leave_rules.py:279](../apps/hrms/services/leave_rules.py#L279) (`can_cancel_request`).

## Ledger

| Method and path | Route | Service | Access |
|---|---|---|---|
| `GET /leave/ledger` | [list_leave_ledger:170](../apps/hrms/api/routes.py#L170) | [ledger.py:87](../apps/hrms/services/ledger.py#L87) | Own ledger; HR for anyone |
| `POST /leave/ledger/corrections` | [create_leave_correction:189](../apps/hrms/api/routes.py#L189) | [ledger.py:114](../apps/hrms/services/ledger.py#L114) | HR |

- **List filters:** `employee_id`, `year`, `kind`, `limit`, `offset`. `kind` is `quarter_credit`,
  `leave_taken`, `year_end_expiry` or `correction`.
- **Corrections** return 201. The body needs `employee_id`, a non-zero `days` and a `note`; `request_id`
  is optional and must belong to the same employee. `days` is from -60 to 60. HR cannot correct their own
  balance; another HR person must do it. Entries cannot be edited or deleted, so fix a mistake with another correction.

## Calendar and holidays

| Method and path | Route | Service | Access |
|---|---|---|---|
| `GET /leave/calendar` | [get_leave_calendar:201](../apps/hrms/api/routes.py#L201) | [calendar.py:46](../apps/hrms/services/calendar.py#L46) | Own leave, direct reports and managed teams; HR sees everyone |
| `GET /holidays` | [list_holidays:213](../apps/hrms/api/routes.py#L213) | [holidays.py:17](../apps/hrms/services/holidays.py#L17) | Any signed-in user |
| `POST /holidays` | [create_holiday:223](../apps/hrms/api/routes.py#L223) | [holidays.py:24](../apps/hrms/services/holidays.py#L24) | HR |
| `PATCH /holidays/{holiday_id}` | [update_holiday:229](../apps/hrms/api/routes.py#L229) | [holidays.py:46](../apps/hrms/services/holidays.py#L46) | HR |
| `DELETE /holidays/{holiday_id}` | [delete_holiday:236](../apps/hrms/api/routes.py#L236) | [holidays.py:75](../apps/hrms/services/holidays.py#L75) | HR |

- The calendar requires `from_day` and `to_day`, at most 366 days apart; `team_id` is optional. It shows
  pending and approved leave, without reasons.
- The holiday list accepts `year`, `from_day` and `to_day`.
- Creating a holiday returns 201 and deleting returns 204. A duplicate date returns 409.
- `PATCH` needs both `day` and `name`, even if only one changes.
- Changing holidays does not recalculate existing leave requests.

## Notifications

| Method and path | Route | Service | Access |
|---|---|---|---|
| `GET /notifications` | [list_notifications:242](../apps/hrms/api/routes.py#L242) | [notifications.py:241](../apps/hrms/services/notifications.py#L241) | Own notifications |
| `POST /notifications/{notification_id}/read` | [mark_notification_read:254](../apps/hrms/api/routes.py#L254) | [notifications.py:257](../apps/hrms/services/notifications.py#L257) | Own notifications |

The list accepts `unread_only`, `limit` and `offset`.

**Overlap:** the recruitment merge added shared endpoints at `GET /api/v1/notifications/` and
`POST /api/v1/notifications/{notification_id}/read/`, in [apps/core/api/routes.py](../apps/core/api/routes.py).
Their paths, filters and response shapes differ from these. Agree on one pair before the frontend
builds the inbox.

## Jobs

| Method and path | Route | Service | Access |
|---|---|---|---|
| `POST /leave/jobs/quarterly-credits` | [trigger_quarterly_credits:261](../apps/hrms/api/routes.py#L261) | [accrual.py:40](../apps/hrms/services/accrual.py#L40) | HR |
| `POST /leave/jobs/year-end` | [trigger_year_end:272](../apps/hrms/api/routes.py#L272) | [accrual.py:107](../apps/hrms/services/accrual.py#L107), or [:181](../apps/hrms/services/accrual.py#L181) with `with_q1` | HR |
| `POST /leave/jobs/escalate` | [trigger_escalation:305](../apps/hrms/api/routes.py#L305) | [escalation.py:35](../apps/hrms/services/escalation.py#L35) | HR |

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
reasons, limits and manager changes.

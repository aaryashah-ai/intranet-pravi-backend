# Leave management API: endpoint locations

Where each of the 24 leave endpoints is defined, which code runs behind it, who may call it
and what it accepts. Written for backend and frontend developers working on Leave.

Checked against commit `1ed8c88` (29 December 2026). Line links move as code changes; if one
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
  See [GOOGLE_AUTH.md](GOOGLE_AUTH.md).
- **CSRF:** `POST`, `PATCH` and `DELETE` also need the CSRF cookie and an `X-CSRFToken` header.
  Get a token from `GET /accounts/csrf/`.
- **No trailing slash:** leave paths do not end in `/`, unlike the people endpoints.
- **Interactive docs:** `/api/v1/docs` on a running server.

"HR" below means any user with the `leave.manage` permission, whatever their role.
"Employee" means a signed-in user who has an employee record.

## Overview

| Method and path | Route | Service | Access |
|---|---|---|---|
| `GET /leave/settings` | [get_leave_settings:48](../apps/hrms/api/routes.py#L48) | None; calls [queries/settings.py:6](../apps/hrms/queries/settings.py#L6) | Any signed-in user |
| `GET /leave/dashboard` | [get_leave_dashboard:53](../apps/hrms/api/routes.py#L53) | Combines the ledger, requests and holidays services | Employee, own data |
| `GET /leave/balance` | [get_leave_balance:74](../apps/hrms/api/routes.py#L74) | [ledger.py:64](../apps/hrms/services/ledger.py#L64) | Own balance; HR for anyone |
| `POST /leave/calculate-days` | [calculate_leave_days:79](../apps/hrms/api/routes.py#L79) | [calendar.py:20](../apps/hrms/services/calendar.py#L20) | Any signed-in user |

- `balance` takes an optional `employee_id` query parameter.
- `calculate-days` takes `from_day` and `to_day` in the body. It returns working days and lists the
  weekends and holidays it excluded. It saves nothing.

## Leave requests

| Method and path | Route | Service | Access |
|---|---|---|---|
| `GET /leave/requests` | [list_leave_requests:86](../apps/hrms/api/routes.py#L86) | [requests.py:158](../apps/hrms/services/requests.py#L158) | Own requests; HR for `scope=all` |
| `POST /leave/requests` | [submit_leave_request:107](../apps/hrms/api/routes.py#L107) | [requests.py:62](../apps/hrms/services/requests.py#L62) | Active employee |
| `GET /leave/requests/{request_id}` | [get_leave_request_detail:119](../apps/hrms/api/routes.py#L119) | [requests.py:199](../apps/hrms/services/requests.py#L199) | Applicant, assigned approver, CC recipient or HR |
| `POST /leave/requests/{request_id}/cancel` | [cancel_leave_request:124](../apps/hrms/api/routes.py#L124) | [requests.py:219](../apps/hrms/services/requests.py#L219) | Applicant or HR |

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
- **Cancel** takes an optional `note`. Applicants can cancel approved leave only before it starts.
  Cancelling approved leave returns the days to the balance.

## Approvals

| Method and path | Route | Service | Access |
|---|---|---|---|
| `GET /leave/approvals` | [list_leave_approvals:130](../apps/hrms/api/routes.py#L130) | [approvals.py:34](../apps/hrms/services/approvals.py#L34) | Assigned approver; HR also sees escalated requests |
| `GET /leave/approvals/{request_id}` | [get_leave_approval_detail:142](../apps/hrms/api/routes.py#L142) | [approvals.py:65](../apps/hrms/services/approvals.py#L65) | Assigned approver or HR |
| `POST /leave/approvals/{request_id}/approve` | [approve_leave_request:147](../apps/hrms/api/routes.py#L147) | [approvals.py:84](../apps/hrms/services/approvals.py#L84) | Assigned approver; HR if escalated or the approver is inactive |
| `POST /leave/approvals/{request_id}/reject` | [reject_leave_request:155](../apps/hrms/api/routes.py#L155) | [approvals.py:171](../apps/hrms/services/approvals.py#L171) | Same as approve |

- The list shows `pending` requests by default. It accepts `status`, `limit` and `offset`.
- `decision_note` is optional when approving and required when rejecting.
- Nobody can approve or reject their own leave, including HR.
- Deciding a request that is no longer pending returns 409. Approving without enough balance returns 422.

The decision rules are in [leave_rules.py:260](../apps/hrms/services/leave_rules.py#L260)
(`can_decide_request`) and [leave_rules.py:279](../apps/hrms/services/leave_rules.py#L279) (`can_cancel_request`).

## Ledger

| Method and path | Route | Service | Access |
|---|---|---|---|
| `GET /leave/ledger` | [list_leave_ledger:162](../apps/hrms/api/routes.py#L162) | [ledger.py:87](../apps/hrms/services/ledger.py#L87) | Own ledger; HR for anyone |
| `POST /leave/ledger/corrections` | [create_leave_correction:181](../apps/hrms/api/routes.py#L181) | [ledger.py:114](../apps/hrms/services/ledger.py#L114) | HR |

- **List filters:** `employee_id`, `year`, `kind`, `limit`, `offset`. `kind` is `quarter_credit`,
  `leave_taken`, `year_end_expiry` or `correction`.
- **Corrections** return 201. The body needs `employee_id`, a non-zero `days` and a `note`; `request_id`
  is optional. Entries cannot be edited or deleted, so fix a mistake with another correction.

## Calendar and holidays

| Method and path | Route | Service | Access |
|---|---|---|---|
| `GET /leave/calendar` | [get_leave_calendar:193](../apps/hrms/api/routes.py#L193) | [calendar.py:44](../apps/hrms/services/calendar.py#L44) | Own leave, direct reports and managed teams; HR sees everyone |
| `GET /holidays` | [list_holidays:205](../apps/hrms/api/routes.py#L205) | [holidays.py:18](../apps/hrms/services/holidays.py#L18) | Any signed-in user |
| `POST /holidays` | [create_holiday:215](../apps/hrms/api/routes.py#L215) | [holidays.py:25](../apps/hrms/services/holidays.py#L25) | HR |
| `PATCH /holidays/{holiday_id}` | [update_holiday:221](../apps/hrms/api/routes.py#L221) | [holidays.py:47](../apps/hrms/services/holidays.py#L47) | HR |
| `DELETE /holidays/{holiday_id}` | [delete_holiday:228](../apps/hrms/api/routes.py#L228) | [holidays.py:76](../apps/hrms/services/holidays.py#L76) | HR |

- The calendar requires `from_day` and `to_day`, at most 366 days apart; `team_id` is optional. It shows
  pending and approved leave, without reasons.
- The holiday list accepts `year`, `from_day` and `to_day`.
- Creating a holiday returns 201 and deleting returns 204. A duplicate date returns 409.
- `PATCH` needs both `day` and `name`, even if only one changes.
- Changing holidays does not recalculate existing leave requests.

## Notifications

| Method and path | Route | Service | Access |
|---|---|---|---|
| `GET /notifications` | [list_notifications:234](../apps/hrms/api/routes.py#L234) | [notifications.py:220](../apps/hrms/services/notifications.py#L220) | Own notifications |
| `POST /notifications/{notification_id}/read` | [mark_notification_read:246](../apps/hrms/api/routes.py#L246) | [notifications.py:236](../apps/hrms/services/notifications.py#L236) | Own notifications |

The list accepts `unread_only`, `limit` and `offset`.

**Overlap:** the recruitment merge added shared endpoints at `GET /api/v1/notifications/` and
`POST /api/v1/notifications/{notification_id}/read/`, in [apps/core/api/routes.py](../apps/core/api/routes.py).
Their paths, filters and response shapes differ from these. Agree on one pair before the frontend
builds the inbox.

## Jobs

| Method and path | Route | Service | Access |
|---|---|---|---|
| `POST /leave/jobs/quarterly-credits` | [trigger_quarterly_credits:253](../apps/hrms/api/routes.py#L253) | [accrual.py:36](../apps/hrms/services/accrual.py#L36) | HR |
| `POST /leave/jobs/year-end` | [trigger_year_end:264](../apps/hrms/api/routes.py#L264) | [accrual.py:97](../apps/hrms/services/accrual.py#L97), or [:168](../apps/hrms/services/accrual.py#L168) with `with_q1` | HR |
| `POST /leave/jobs/escalate` | [trigger_escalation:297](../apps/hrms/api/routes.py#L297) | [escalation.py:36](../apps/hrms/services/escalation.py#L36) | HR |

- `quarterly-credits` takes `{"period": "2027-Q1"}`.
- `year-end` takes `{"year": 2026, "with_q1": true}`. `with_q1` also credits the next year's first quarter.
- `escalate` takes no body.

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
| 422 | Wrong body format, not enough balance, or no approver available |

Lists return a plain array with no total count. Where `limit` is accepted it defaults to 50, with a maximum of 200.

## Known issues

- **Both detail endpoints return 500** once a request has history, which starts at submission:
  `GET /leave/requests/{request_id}` and `GET /leave/approvals/{request_id}`. Audit values arrive as text
  where the response expects objects.
- **Fix that together with the CC privacy change.** CC recipients would otherwise see private leave reasons
  as soon as the 500 is fixed.

## Tests

[apps/hrms/tests/test_api.py](../apps/hrms/tests/test_api.py) covers the main HTTP workflow. It does not
call every endpoint; the two broken detail endpoints are among those missing.

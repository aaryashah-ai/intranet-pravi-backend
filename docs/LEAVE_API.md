# Leave management API: endpoint locations

Where each of the 29 leave endpoints is defined, which code runs behind it, who may call it
and what it accepts. Written for backend and frontend developers working on Leave.

Checked on 30 December 2026. Line links move as code changes; if one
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
| `GET /leave/settings` | [get_leave_settings:65](../apps/hrms/api/routes.py#L65) | None; calls [queries/settings.py:16](../apps/hrms/queries/settings.py#L16) | Any signed-in user |
| `PATCH /leave/settings` | [update_leave_settings:70](../apps/hrms/api/routes.py#L70) | [team_settings.py:26](../apps/people/services/team_settings.py#L26) | Super admin |
| `GET /leave/dashboard` | [get_leave_dashboard:76](../apps/hrms/api/routes.py#L76) | Combines the ledger, requests and holidays services | Employee, own data |
| `GET /leave/balance` | [get_leave_balance:97](../apps/hrms/api/routes.py#L97) | [ledger.py:80](../apps/hrms/services/ledger.py#L80) | Own balance; HR for anyone |
| `POST /leave/calculate-days` | [calculate_leave_days:102](../apps/hrms/api/routes.py#L102) | [calendar.py:22](../apps/hrms/services/calendar.py#L22) | Any signed-in user |

- `settings` returns the company's numbers. `balance` uses the employee's own team, which may have different ones.
  `PATCH` changes the company's numbers, the same ones as `PATCH /api/v1/people/team-settings/`.
- `balance` takes an optional `employee_id` query parameter. It and `dashboard` include `birthday_leave`: `status`
  (`credited`, `not_credited` or `no_date_of_birth`) and `day`, this year's birthday or `null`.
- `total_taken` leaves out approved leave that was withdrawn later.
- `calculate-days` takes `from_day`, `to_day` and optionally `day_part` in the body. It returns working days and lists the
  weekends, holidays and the employee's own credited birthday it excluded. It saves nothing. The range can be at most 366 days.

## Leave requests

| Method and path | Route | Service | Access |
|---|---|---|---|
| `GET /leave/requests` | [list_leave_requests:109](../apps/hrms/api/routes.py#L109) | [requests.py:152](../apps/hrms/services/requests.py#L152) | Own requests; a manager's own people for `scope=team`; HR for `scope=all` |
| `POST /leave/requests` | [submit_leave_request:134](../apps/hrms/api/routes.py#L134) | [requests.py:51](../apps/hrms/services/requests.py#L51) | Active employee |
| `GET /leave/requests/{request_id}` | [get_leave_request_detail:147](../apps/hrms/api/routes.py#L147) | [requests.py:198](../apps/hrms/services/requests.py#L198) | Applicant, assigned approver, the applicant's manager or team manager, CC recipient or HR |
| `POST /leave/requests/{request_id}/cancel` | [cancel_leave_request:152](../apps/hrms/api/routes.py#L152) | [requests.py:224](../apps/hrms/services/requests.py#L224) | Applicant or HR |
| `POST /leave/requests/{request_id}/documents` | [add_leave_document:158](../apps/hrms/api/routes.py#L158) | [documents.py:68](../apps/hrms/services/documents.py#L68) | Applicant |
| `GET /leave/documents/{document_id}/content` | [get_leave_document:163](../apps/hrms/api/routes.py#L163) | [documents.py:100](../apps/hrms/services/documents.py#L100) | As for the request, without CC recipients |
| `POST /leave/birthdays` | [credit_birthday_leave:169](../apps/hrms/api/routes.py#L169) | [requests.py:310](../apps/hrms/services/requests.py#L310) | HR, never for themselves |

- **List filters:** `scope` (`mine`, `team` or `all`), `employee_id` (with `team` or `all`), `status`, `leave_type`, `from_day`, `to_day`, `limit`, `offset`.
  Credited birthdays are left out unless you ask for `leave_type=birthday`.
- **Leave history of a team member:** `scope=team&employee_id=…` returns all their requests, whatever the status. Without
  `employee_id` it returns everyone whose leave the viewer manages under the [team rules](#who-sees-whose-leave). Someone who
  manages nobody gets an empty list.
- **Submit** returns 201. The backend chooses the approver and calculates the days. Example body:

  ```json
  {
    "leave_type": "leave",
    "from_day": "2027-01-11",
    "to_day": "2027-01-12",
    "day_part": "full",
    "reason": "Family event",
    "cc_employee_ids": []
  }
  ```

- **Half days:** `day_part` is `full` (default), `first_half` or `second_half`. Half a day needs the same `from_day` and
  `to_day`, or it returns 400, and counts as 0.5 days. Both halves of one day can be asked for separately. An approver who is
  away for half a day still counts as available. Birthday leave is always a full day.
- **Submit errors:** 409 if the dates overlap another request; 422 if the balance is too low.
- **Birthday leave** cannot be requested. See [Birthday leave](#birthday-leave).
- **Limits:** `reason` and notes up to 1,000 characters, 10 CC recipients, 366 days.
- **Detail for CC recipients** has `reason` and `decision_note` as `null`, and empty `documents` and `history`.
- **Cancel** takes an optional `note`. Applicants, including HR, can cancel approved leave only before it starts.
  Cancelling approved leave returns the days to the balance.

### Documents

Supporting files such as a medical certificate. They are optional.

- **Add:** submit the request first, then send each file as the form field `file`. It returns 201. Only the applicant can add
  files, while the request is pending or approved, because certificates often come later.
- **Limits:** PDF, JPG or PNG, 5 MB each, five for each request. Password-protected PDFs are refused.
- **Read:** lists, details, approvals and the calendar include `documents`: `id`, `file_name`, `mime_type`, `size_bytes` and
  `uploaded_at`, only for people who may open them. Add `?download=true` to `content` to save the file. After a change, such as
  approving, `documents` is `null` because it is not read again.
- **Protection:** files are encrypted, and row-level security repeats the access rule. The audit trail records each upload and
  each time someone other than the applicant opens a file, without the file name.
- Files cannot be changed or deleted, and there is no rule yet for how long to keep them.

| Status | Reason |
|---|---|
| 400 | Wrong type, damaged, empty or too large |
| 403 | Not the applicant |
| 404 | No such document, or not for this person |
| 409 | The request was rejected or cancelled, or already has five documents |
| 413 | The upload is larger than 6 MB |

### Birthday leave

HR credits it with `POST /leave/birthdays` and `{"employee_id": "…", "year": 2027}`. `year` is this year or the next, and
this year if left out. It returns 201 with the approved leave.

- The day off is the exact birthday; 28 February for someone born on 29 February. The balance does not change.
- The employee is notified, and their manager and HR see the day in the calendar, never the year of birth. Other colleagues do not.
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
| `GET /leave/approvals` | [list_leave_approvals:175](../apps/hrms/api/routes.py#L175) | [approvals.py:34](../apps/hrms/services/approvals.py#L34) | Assigned approver; HR also sees escalated requests |
| `GET /leave/approvals/{request_id}` | [get_leave_approval_detail:187](../apps/hrms/api/routes.py#L187) | [approvals.py:66](../apps/hrms/services/approvals.py#L66) | Assigned approver or HR |
| `POST /leave/approvals/{request_id}/approve` | [approve_leave_request:192](../apps/hrms/api/routes.py#L192) | [approvals.py:86](../apps/hrms/services/approvals.py#L86) | Assigned approver; HR if escalated or the approver is inactive |
| `POST /leave/approvals/{request_id}/reject` | [reject_leave_request:200](../apps/hrms/api/routes.py#L200) | [approvals.py:173](../apps/hrms/services/approvals.py#L173) | Same as approve |

- The list shows `pending` requests by default. It accepts `status`, `limit` and `offset`.
- `decision_note` is optional when approving and required when rejecting.
- Nobody can approve or reject their own leave, including HR.
- When an employee gets a new manager or department head, their pending requests move to that person, who is
  notified. The earlier manager can no longer open or decide them. Decided requests do not change.
- Deciding a request that is no longer pending returns 409. Approving without enough balance returns 422.

The decision rules are in [leave_rules.py:273](../apps/hrms/services/leave_rules.py#L273)
(`can_decide_request`) and [leave_rules.py:292](../apps/hrms/services/leave_rules.py#L292) (`can_cancel_request`).

## Ledger

| Method and path | Route | Service | Access |
|---|---|---|---|
| `GET /leave/ledger` | [list_leave_ledger:207](../apps/hrms/api/routes.py#L207) | [ledger.py:104](../apps/hrms/services/ledger.py#L104) | Own ledger; HR for anyone |
| `POST /leave/ledger/corrections` | [create_leave_correction:226](../apps/hrms/api/routes.py#L226) | [ledger.py:131](../apps/hrms/services/ledger.py#L131) | HR |

- **List filters:** `employee_id`, `year`, `kind`, `limit`, `offset`. `kind` is `quarter_credit`,
  `leave_taken`, `year_end_expiry` or `correction`.
- **Corrections** return 201. The body needs `employee_id`, a non-zero `days` and a `note`; `request_id`
  is optional and must belong to the same employee. `days` is from -60 to 60. HR cannot correct their own
  balance; another HR person must do it. Entries cannot be edited or deleted, so fix a mistake with another correction.

## Calendar and holidays

| Method and path | Route | Service | Access |
|---|---|---|---|
| `GET /leave/calendar` | [get_leave_calendar:238](../apps/hrms/api/routes.py#L238) | [calendar.py:50](../apps/hrms/services/calendar.py#L50) | Own leave and what the [team rules](#who-sees-whose-leave) allow; HR sees everyone |
| `GET /leave/team-today` | [get_team_today:250](../apps/hrms/api/routes.py#L250) | [calendar.py:83](../apps/hrms/services/calendar.py#L83) | Same rules as the calendar |
| `GET /holidays` | [list_holidays:255](../apps/hrms/api/routes.py#L255) | [holidays.py:17](../apps/hrms/services/holidays.py#L17) | Any signed-in user |
| `POST /holidays` | [create_holiday:265](../apps/hrms/api/routes.py#L265) | [holidays.py:24](../apps/hrms/services/holidays.py#L24) | HR |
| `PATCH /holidays/{holiday_id}` | [update_holiday:271](../apps/hrms/api/routes.py#L271) | [holidays.py:46](../apps/hrms/services/holidays.py#L46) | HR |
| `DELETE /holidays/{holiday_id}` | [delete_holiday:278](../apps/hrms/api/routes.py#L278) | [holidays.py:75](../apps/hrms/services/holidays.py#L75) | HR |

- The calendar requires `from_day` and `to_day`, at most 366 days apart; `team_id` is optional. It never
  returns reasons.
- Each calendar item has `access`: `own`, `teammate`, `manager` or `hr`. `leave_type`, `day_part` and `days` are
  `null` when the viewer may not see them. If they may only know who is away today, `from_day` and `to_day` are both today.
- `people` lists everyone whose leave the viewer may see, themselves included, also people without leave in the range.
- `birthdays` lists credited birthdays of the viewer and of the people whose leave they manage; HR gets everyone's:
  `employee_id`, `employee_name` and `day`. They are not in `leaves`.
- `team-today` returns `day` and `people`: the viewer's team and the people they manage. `away` is true during
  approved leave, and `day_part` says for how much of it. `returns_on` is today for a first half; otherwise it is the next working day without leave, or `null` if the dates are hidden. HR can pass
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
| `none` (starting value) | Nothing |
| `today` | Who is away today, without the real dates |
| `dates` | Approved leave: name and dates |
| `details` | Also the leave type and pending requests |

| `manager_leave_scope` | Whose leave a manager sees, in full |
|---|---|
| `reports` | Direct reports |
| `team` (starting value) | Direct reports and the team they manage |
| `team_and_below` | Also the teams below it |

Teammates never see birthdays, reasons, leave that has ended, or people who have left. Child teams are not teammates and have
their own rules. Seeing leave never allows deciding it. The rules are applied inside the database by
`app_leave_access` and `app_visible_leave`, in
[0013_team_settings.sql](../apps/common/db/schema/0013_team_settings.sql) and
[0014_birthday_credit.sql](../apps/common/db/schema/0014_birthday_credit.sql). `app_birthdays` is in
[0017_private_leave.sql](../apps/common/db/schema/0017_private_leave.sql). The current `app_visible_leave` is in
[0018_half_days_and_documents.sql](../apps/common/db/schema/0018_half_days_and_documents.sql).

## Notifications

| Method and path | Route | Service | Access |
|---|---|---|---|
| `GET /notifications` | [list_notifications:284](../apps/hrms/api/routes.py#L284) | [notifications.py:258](../apps/hrms/services/notifications.py#L258) | Own notifications |
| `POST /notifications/{notification_id}/read` | [mark_notification_read:296](../apps/hrms/api/routes.py#L296) | [notifications.py:274](../apps/hrms/services/notifications.py#L274) | Own notifications |

The list accepts `unread_only`, `limit` and `offset`.

**Overlap:** the recruitment merge added shared endpoints at `GET /api/v1/notifications/` and
`POST /api/v1/notifications/{notification_id}/read/`, in [apps/core/api/routes.py](../apps/core/api/routes.py).
Their paths, filters and response shapes differ from these. The frontend uses the shared pair.

## Jobs

| Method and path | Route | Service | Access |
|---|---|---|---|
| `POST /leave/jobs/quarterly-credits` | [trigger_quarterly_credits:303](../apps/hrms/api/routes.py#L303) | [accrual.py:39](../apps/hrms/services/accrual.py#L39) | HR |
| `POST /leave/jobs/year-end` | [trigger_year_end:314](../apps/hrms/api/routes.py#L314) | [accrual.py:106](../apps/hrms/services/accrual.py#L106), or [:179](../apps/hrms/services/accrual.py#L179) with `with_q1` | HR |
| `POST /leave/jobs/escalate` | [trigger_escalation:347](../apps/hrms/api/routes.py#L347) | [escalation.py:35](../apps/hrms/services/escalation.py#L35) | HR |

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
[test_half_days_and_documents.py](../apps/hrms/tests/test_half_days_and_documents.py) covers half days, the history of a team member
and documents.

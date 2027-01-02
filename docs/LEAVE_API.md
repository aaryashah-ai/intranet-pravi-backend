# Leave management API: endpoint locations

Where each leave endpoint is defined, which code runs behind it, who may call it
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

## Permissions

HR and super admins have all of these by default, except that only super admins have `leave.types`. A super admin can give them one by one, to a person or in a
[created role](PEOPLE_API.md#created-roles).

| Permission | Allows |
|---|---|
| `leave.requests` | See everyone's requests, reasons, documents and calendar. Decides nothing |
| `leave.approve` | Decide requests and withdrawals that moved to HR, and take back approved leave. Needs `leave.requests` |
| `leave.view` | See everyone's balances. Admins have it too |
| `leave.types` | Add, rename and remove [leave types](#leave-types). Only super admins have it to start with. Needs `leave.manage` |
| `leave.manage` | Change balances and the leave policy, run the credits, and credit or take back birthday and anniversary days. It shows no requests |
| `holidays.manage` | Change holidays. Admins have it too |

Managers need none of them: they see and decide the leave of their own people. The database repeats these rules.

"Employee" below means a signed-in user who has an employee record.

## Overview

| Method and path | Route | Service | Access |
|---|---|---|---|
| `GET /leave/settings` | [get_leave_settings](../apps/hrms/api/routes.py#L77) | None; calls [queries/settings.py:16](../apps/hrms/queries/settings.py#L16) | Any signed-in user |
| `PATCH /leave/settings` | [update_leave_settings](../apps/hrms/api/routes.py#L82) | [team_settings.py](../apps/people/services/team_settings.py) | `leave.manage` or super admin |
| `GET /leave/dashboard` | [get_leave_dashboard](../apps/hrms/api/routes.py#L116) | Combines the ledger, requests and holidays services | Employee, own data |
| `GET /leave/balance` | [get_leave_balance](../apps/hrms/api/routes.py#L137) | [ledger.py](../apps/hrms/services/ledger.py) | Own balance; `leave.view` or `leave.manage` for anyone |
| `GET /leave/balances` | [list_leave_balances](../apps/hrms/api/routes.py#L142) | [ledger.py](../apps/hrms/services/ledger.py) | `leave.view` or `leave.manage`; everyone who works here |
| `GET /leave/celebrations` | [list_celebrations](../apps/hrms/api/routes.py#L232) | [special_days.py](../apps/hrms/services/special_days.py) | Any signed-in user; name and day, never the year |
| `POST /leave/calculate-days` | [calculate_leave_days](../apps/hrms/api/routes.py#L148) | [calendar.py](../apps/hrms/services/calendar.py) | Any signed-in user |

- `leave_is_active` in `settings` and in a balance is `false` when ordinary leave was [removed](#leave-types). Then only `types` counts.
- `settings` returns the company's numbers. `balance` uses the employee's own team, which may have different ones.
  `PATCH` changes the company's numbers: `leave_days`, `leave_every` (`month`, `quarter`, `half_year` or `year`),
  `leave_credit_day`, `leave_carry_limit` and `escalate_after_days`. A new schedule starts when the current period ends; until then `settings`
  shows it as the next one. It returns 409 while a team has its own number of days.
- **Working days:** Sunday is off, and so are the Saturdays in `saturdays_off`, counted 1 to 5 within the month. It starts as
  `[2, 4]` (leave policy 4.2) and only a super admin changes it. It applies to requests sent from then on. Escalation still
  counts Monday to Friday. The calendar returns `saturdays_off` too.
- **Who the policy covers:** an employee's `leave_group` is `consultant`, `support` (HR, Admin or Finance), `intern` (3 months
  or more) or `short_intern`. `support` and `short_intern` get no credits, no birthday or anniversary day and no leave without
  a balance except maternity. Their personal leave requests are unpaid beyond what is in their balance. The next daily run
  takes back what the current period gave them. No intern may ask for work from home. Only a super admin changes their own.
- `leave_carry_limit` is `null` when every unused day is carried over, as the leave policy says for personal leave (5.1.3).
- Someone who joins during a period gets ordinary leave for the part of it they work, to the nearest half day, with the next
  daily run. When someone has a last working day, that run works out their period again in the same way (5.1.5); days taken
  beyond it leave the balance below zero.
- `leave_credit_day` is 1 to 28, in the first month of each period. `leave_next_credit` is the next date. If the day is moved to one
  that has passed, days not given yet come with the next daily run in that month. After that month they wait for the next period.
- `balance` takes an optional `employee_id` query parameter. It and `dashboard` include `birthday_leave` and
  `anniversary_leave`: whether this year's day was credited, and the day or `null`. The whole value is `null` when the policy does not
  give that day on the date itself this year.
- `unpaid_days` in a balance counts the unpaid days of approved leave. `types` has the same numbers for each other leave type with a
  balance; the other numbers are ordinary leave.
- `total_taken` leaves out approved leave that was withdrawn later.
- `calculate-days` takes `from_day`, `to_day` and optionally `day_part` and `leave_type_id` in the body. It returns working days, how many
  of them would be [unpaid](#unpaid-days), and lists the
  weekends, holidays and the employee's own credited days it excluded. It saves nothing. The range can be at most 366 days.

### Leave types

| Method and path | Route | Service | Access |
|---|---|---|---|
| `GET /leave/types` | [list_leave_types](../apps/hrms/api/routes.py#L88) | [leave_types.py](../apps/hrms/services/leave_types.py) | Any signed-in user |
| `POST /leave/types` | [create_leave_type](../apps/hrms/api/routes.py#L94) | [leave_types.py](../apps/hrms/services/leave_types.py) | `leave.types` |
| `PATCH /leave/types/{type_id}` | [update_leave_type](../apps/hrms/api/routes.py#L99) | [leave_types.py](../apps/hrms/services/leave_types.py) | `leave.types` for the name; `leave.manage` is enough for the numbers |
| `DELETE /leave/types/{type_id}` | [remove_leave_type](../apps/hrms/api/routes.py#L104) | [leave_types.py](../apps/hrms/services/leave_types.py) | `leave.types` |
| `POST /leave/types/{type_id}/restore` | [routes.py](../apps/hrms/api/routes.py) | [leave_types.py](../apps/hrms/services/leave_types.py) | `leave.types` |
| `GET /leave/types/removed` | [routes.py](../apps/hrms/api/routes.py) | [leave_types.py](../apps/hrms/services/leave_types.py) | Any signed-in user |
| `DELETE /leave/types/ordinary` and `POST …/ordinary/restore` | [routes.py](../apps/hrms/api/routes.py) | [leave_types.py](../apps/hrms/services/leave_types.py) | `leave.types` |

- Ordinary leave is what the leave policy calls personal leave.
- **Bereavement, paternity and maternity leave** have `per_occasion` true: no balance and no credits. People ask for them when
  the occasion comes, and they are approved like other leave. `leave_days` is the most days each time, and 0 sets no number.
  None of those days are unpaid. A balance lists them in `occasion_types`. Only their name and days change.
- **Work from home** is at most 6 days at a time (`leave_days`) and 12 a year (`year_limit`). Nobody counts as away for it:
  the calendar marks it `working`, and their requests to decide do not move to HR. **Comp off** is 1 day at a time.
- Sick leave is personal leave (5.1), so there is no separate type for it.
- The list has every type except ordinary leave, which is in `settings`. `special` is `birthday` or `anniversary` for those two, and
  `null` for added types such as sick leave.
- **Birthday and wedding anniversary** start with `on_date` true: one day off on the [date itself](#birthday-leave), and
  `leave_next_credit` is `null`. With `PATCH` and `on_date` false they are given like other types: `leave_days` on a day of the month,
  into a balance, and people ask for them. Only people whose date is on record get days, the first anniversary a year after the wedding.
- A change of `on_date` starts on 1 January, so nobody gets both in one year. `other_way_until` is the last day of the old way. Changing it
  back before that day undoes it at once.
- **Removing** works for every type. Ordinary leave, birthday and wedding anniversary can be restored with the numbers and balances they
  had; credits missed meanwhile are not made up. `removed` lists the last two. Days off that were already given stay. While ordinary leave is
  removed, a request or correction without `leave_type_id` returns 400.
- `POST` takes `name`, `leave_days`, `leave_every`, `leave_credit_day`, `leave_carry_limit` and `starts`. With `now` everyone gets the
  days of the current period at once; with `next` they come with the next period.
- Each type has its own balance and credits, and is requested and approved like ordinary leave.
- After `DELETE` nobody can ask for the type or gets days for it. Earlier requests stay, and waiting ones are still decided.
- In requests `leave_type` stays `leave`. `leave_type_id` and `leave_type_name` say which added type it is, and are `null` for ordinary
  leave. Copied people and teammates always get `null`, and messages never name the type.
- A name that is in use returns 409.

## Leave requests

| Method and path | Route | Service | Access |
|---|---|---|---|
| `GET /leave/requests` | [list_leave_requests](../apps/hrms/api/routes.py#L156) | [requests.py](../apps/hrms/services/requests.py) | Own requests; a manager's own people for `scope=team`; `leave.requests` for `scope=all` |
| `POST /leave/requests` | [submit_leave_request](../apps/hrms/api/routes.py#L181) | [requests.py](../apps/hrms/services/requests.py) | Active employee |
| `POST /leave/requests/with-documents` | [routes.py](../apps/hrms/api/routes.py) | [requests.py](../apps/hrms/services/requests.py) | Active employee |
| `GET /leave/requests/{request_id}` | [get_leave_request_detail](../apps/hrms/api/routes.py#L193) | [requests.py](../apps/hrms/services/requests.py) | Applicant, assigned approver, the applicant's manager or team manager, CC recipient or `leave.requests` |
| `POST /leave/requests/{request_id}/cancel` | [cancel_leave_request](../apps/hrms/api/routes.py#L198) | [requests.py](../apps/hrms/services/requests.py) | The applicant while it waits; `leave.approve` for approved leave of others |
| `POST /leave/requests/{request_id}/withdrawals` | [routes.py](../apps/hrms/api/routes.py) | [withdrawals.py](../apps/hrms/services/withdrawals.py) | Applicant, for approved leave that has not started |
| `POST /leave/withdrawals/{withdrawal_id}/approve` | [approve_leave_withdrawal](../apps/hrms/api/routes.py#L209) | [withdrawals.py](../apps/hrms/services/withdrawals.py) | The approver; `leave.approve` if it moved to HR |
| `POST /leave/withdrawals/{withdrawal_id}/reject` | [reject_leave_withdrawal](../apps/hrms/api/routes.py#L215) | [withdrawals.py](../apps/hrms/services/withdrawals.py) | Same as approve |
| `GET /leave/documents/{document_id}/content` | [get_leave_document](../apps/hrms/api/routes.py#L220) | [documents.py](../apps/hrms/services/documents.py) | As for the request, CC recipients included |
| `POST /leave/birthdays` | [routes.py](../apps/hrms/api/routes.py) | [special_days.py](../apps/hrms/services/special_days.py) | `leave.manage`, never for themselves |

- **List filters:** `scope` (`mine`, `team` or `all`), `employee_id` (with `team` or `all`), `status`, `leave_type`, `from_day`, `to_day`, `limit`, `offset`.
  Credited days are left out unless you ask for `leave_type=birthday` or `anniversary`.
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
    "starts_midday": false,
    "ends_midday": false,
    "reason": "Family event",
    "cc_employee_ids": [],
    "leave_type_id": null,
    "accept_unpaid": 0
  }
  ```

- **Half days:** `day_part` is `full` (default), `first_half` or `second_half`. Half a day needs the same `from_day` and
  `to_day`, or it returns 400, and counts as 0.5 days. Both halves of one day can be asked for separately. An approver who is
  away for half a day still counts as available. Birthday leave is always a full day.
- **Half days in longer leave:** `starts_midday` leaves out the first half of `from_day`, and `ends_midday` the second half of `to_day`.
  Each saves 0.5 days. They need more than one day, or it returns 400, and stay `false` if that day is a weekend or holiday. The free
  half can be used for other leave. Half a day in the middle needs its own request.
- **Submit errors:** 409 if the dates overlap another request; 422 if more days would be unpaid than `accept_unpaid` says.
- **Who decides:** `GET /leave/approver` returns `employee_id`, `name` and `with_hr` for the next request of the signed-in employee, or
  422 when nobody can. It is the manager, then the head of the department, then HR. Nobody else ever
  decides their own leave.
- **Leave of a super admin needs no approval.** It is saved as `approved` with `approver_id` null, and the days come off the balance in
  the same step. Nobody gets an email, Slack message or notification, so `cc` returns 400. Days without balance still need
  `accept_unpaid`. They take it back at once with the cancel endpoint before it starts; after that only HR can. A request they sent
  before this rule and that still waits is decided by someone else. The database allows this for super admins only.
- **Birthday and anniversary leave** cannot be requested. See [below](#birthday-leave).
- **Limits:** `reason` and notes up to 1,000 characters, 10 CC recipients, 366 days.
- **Detail for CC recipients** has the `reason` and the `documents`, with `decision_note` as `null` and an empty `history`. Emails to them hold neither.
- **Cancel** takes an optional `note`. Taking back approved leave returns the days to the balance, once.
- **Withdrawing approved leave** needs an answer. The applicant sends a `reason`; the leave stays approved until the
  approver decides, and the days come back when they approve. Only one withdrawal can wait at a time. It moves to HR after
  the same number of working days as a request. Requests include `withdrawal`, the latest one.

### Unpaid days

Days that the balance does not cover are unpaid. This works the same for every leave type.

- `unpaid_days` of a request says how many. The applicant agrees by sending that number as `accept_unpaid`; otherwise the answer is 422,
  for example "2 of these 5 days would be unpaid".
- Waiting requests use the balance in the order they were sent. They are counted again after every credit, correction, decision or
  cancellation. Approval fixes the number.
- Only the paid days leave the balance, and only those come back when the leave is withdrawn.
- The applicant, their manager and HR see the number, also in emails. Copied people and teammates do not.

### Documents

Supporting files such as a medical certificate. They are optional.

- **Add:** only while sending the request. `with-documents` takes the same fields as a form, and the files in `files`. Everything is saved, or nothing. Nobody can add a file later, also not in the database.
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
| 404 | No such document, or not for this person |
| 413 | The upload is too large |

### Birthday leave

One day a year, for the birthday **or** the wedding anniversary (leave policy 5.2). The person takes it on the date itself,
without anyone's approval, and it is not carried over. This is how it works while `on_date` is set for the
[leave type](#leave-types).

- `GET /leave/own-day?day=` says what a day means for the person asking: `leave_type` (`birthday`, `anniversary` or `null`),
  `status` and `used_on`. `status` is `none` for other days, `available`, `used`, `day_off` (weekend or holiday), `has_leave`
  or `closed`.
- `POST /leave/own-day` with `{"day": "…"}` takes it. It returns 201 with approved leave that has no approver. Nobody is sent
  anything. They may cancel it themselves until the day before.
- For someone who cannot take it, the people who change balances give it with `POST /leave/birthdays` and
  `{"employee_id": "…", "leave_type": "birthday", "year": 2027}`. The employee is told.
- The day off is the exact date; 28 February for someone born on 29 February. The balance does not change.
- The calendar shows everyone the birthday or anniversary. Only the person and those who manage their leave see that they
  are on leave for it. On the dashboard, `celebrations` shows everyone those of the next 30 days, never the year.
- Leave across a day that was taken does not count it.

| Status | Reason |
|---|---|
| 400 | Another year, when given for someone |
| 403 | No `leave_balances.update`, or giving it to themselves |
| 404 | No such employee |
| 409 | The day of that year is already used, there is leave on that date, or the policy does not give the date itself |
| 422 | Not their birthday or anniversary, no date on record, a weekend or holiday, too long ago, or not employed on that day |

## Approvals

| Method and path | Route | Service | Access |
|---|---|---|---|
| `GET /leave/approvals` | [list_leave_approvals](../apps/hrms/api/routes.py#L237) | [approvals.py](../apps/hrms/services/approvals.py) | Assigned approver; `leave.approve` also sees what moved to HR |
| `GET /leave/approvals/{request_id}` | [get_leave_approval_detail](../apps/hrms/api/routes.py#L249) | [approvals.py](../apps/hrms/services/approvals.py) | Assigned approver or `leave.approve` |
| `POST /leave/approvals/{request_id}/approve` | [approve_leave_request](../apps/hrms/api/routes.py#L254) | [approvals.py](../apps/hrms/services/approvals.py) | Assigned approver; `leave.approve` if escalated or the approver is inactive |
| `POST /leave/approvals/{request_id}/accept-from-email` | [accept_leave_from_email](../apps/hrms/api/routes.py#L267) | [email_answers.py](../apps/hrms/services/email_answers.py) | Same as approve, and only the person the email was sent to |
| `POST /leave/approvals/{request_id}/reject` | [reject_leave_request](../apps/hrms/api/routes.py#L273) | [approvals.py](../apps/hrms/services/approvals.py) | Same as approve |

- The list shows `pending` requests by default, together with waiting withdrawals. It accepts `status`, `limit` and `offset`.
- **Part of a request:** `approve` takes `from_day` and `to_day` inside the request, together or not at all. Those days are approved, the
  others are refused, and `decision_note` is required. The request then has the new dates, and `asked_from_day`, `asked_to_day` and
  `asked_days` keep what was asked for. `POST /leave/approvals/{request_id}/calculate-part` returns `working_days` and `unpaid_days`
  for a part without saving. A request for one full day can be approved as half of it, with `day_part` `first_half` or
  `second_half` and that day as `from_day` and `to_day`. Half a day cannot be split. `starts_midday` and
  `ends_midday` only stay if that day is approved; one such day alone becomes `second_half` or `first_half`.
- `decision_note` is optional when approving everything and required when rejecting.
- Nobody can approve or reject their own leave, including HR.
- When an employee gets a new manager or department head, their pending requests move to that person, who is
  notified. The earlier manager can no longer open or decide them. Decided requests do not change.
- Deciding a request that is no longer pending returns 409.

The decision rules are `can_decide_request` and `can_cancel_request` in [leave_rules.py](../apps/hrms/services/leave_rules.py).

### Approve and Reject in emails

Emails that ask for a decision have two buttons, for requests, withdrawals, and both after they moved to HR or to a new manager.

- **Approve** approves everything that was asked for. It opens `/leave/approvals/{id}?answer=accept&key=…`. The page sends the `key` to `accept-from-email`, which approves, and the
  applicant gets the usual email.
- **Reject** opens the same page with the box for the reason, which is required.
- The approver has to be signed in. Someone who is not signs in first and then continues.
- The `key` is signed for one approver and one request, and works for 30 days. Without it, sending an approver a link would be
  enough to make them accept. It is made while sending and never stored.
- Opening the link changes nothing on the server, because mail programs open links to check them.
- Copied people get their own email without buttons.

| Status of `accept-from-email` | Reason |
|---|---|
| 400 | The key is damaged, older than 30 days, or for another request |
| 403 | Sent to someone else, or the request has another approver now |
| 409 | Already decided |

## Ledger

| Method and path | Route | Service | Access |
|---|---|---|---|
| `GET /leave/ledger` | [list_leave_ledger](../apps/hrms/api/routes.py#L280) | [ledger.py](../apps/hrms/services/ledger.py) | Own ledger; `leave.view` or `leave.manage` for anyone |
| `POST /leave/ledger/corrections` | [create_leave_correction](../apps/hrms/api/routes.py#L299) | [ledger.py](../apps/hrms/services/ledger.py) | `leave.manage` |

- **List filters:** `employee_id`, `year`, `kind`, `limit`, `offset`. `kind` is `quarter_credit`,
  `leave_taken`, `year_end_expiry` or `correction`.
- **Corrections** return 201. The body needs `employee_id`, a non-zero `days` and a `note`; `request_id`
  is optional and must belong to the same employee. `leave_type_id` changes the balance of an added type. `days` is from -60 to 60. Nobody corrects their own
  balance, except super admins; for others someone else with `leave.manage` must do it. The employee is told, unless they did it themselves. Entries cannot be edited or deleted, so fix a mistake with another correction.

## Calendar and holidays

| Method and path | Route | Service | Access |
|---|---|---|---|
| `GET /leave/calendar` | [get_leave_calendar](../apps/hrms/api/routes.py#L312) | [calendar.py](../apps/hrms/services/calendar.py) | Own leave and what the [team rules](#who-sees-whose-leave) allow; `leave.requests` sees everyone |
| `GET /leave/team-today` | [get_team_today](../apps/hrms/api/routes.py#L324) | [calendar.py](../apps/hrms/services/calendar.py) | Same rules as the calendar |
| `GET /holidays` | [list_holidays](../apps/hrms/api/routes.py#L329) | [holidays.py](../apps/hrms/services/holidays.py) | Any signed-in user |
| `POST /holidays` | [create_holiday](../apps/hrms/api/routes.py#L339) | [holidays.py](../apps/hrms/services/holidays.py) | `holidays.manage` |
| `PATCH /holidays/{holiday_id}` | [update_holiday](../apps/hrms/api/routes.py#L345) | [holidays.py](../apps/hrms/services/holidays.py) | `holidays.manage` |
| `DELETE /holidays/{holiday_id}` | [delete_holiday](../apps/hrms/api/routes.py#L352) | [holidays.py](../apps/hrms/services/holidays.py) | `holidays.manage` |

- The calendar requires `from_day` and `to_day`, at most 366 days apart; `team_id` is optional. It never
  returns reasons.
- Each calendar item has `access`: `own`, `teammate`, `manager` or `hr`. `leave_type`, `day_part` and `days` are
  `null` when the viewer may not see them. If they may only know who is away today, `from_day` and `to_day` are both today.
- `people` lists everyone whose leave the viewer may see, themselves included, also people without leave in the range.
- `birthdays` lists the birthdays and anniversaries of everyone in `people`: `employee_id`, `employee_name`, `leave_type`,
  `day` and `on_leave`. `on_leave` is true for a day that was taken, and only the person and those who manage their leave get
  it. They are not in `leaves`.
- `team-today` returns `day` and `people`: the viewer's team and the people they manage. `away` is true during
  approved leave, and `day_part` says for how much of it. `returns_on` is today for a first half; otherwise it is the next working day without leave, or `null` if the dates are hidden. People with `leave.requests` can pass
  `team_id` to see any team. People whose leave the viewer may not see are left out, so do not show them as present.
- The holiday list accepts `year`, `from_day` and `to_day`.
- New dates must be in this year or the next, or it returns 400.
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
[0026_leave_types_and_unpaid.sql](../apps/common/db/schema/0026_leave_types_and_unpaid.sql), birthday and anniversary as types in
[0033_every_leave_type_changes.sql](../apps/common/db/schema/0033_every_leave_type_changes.sql), and `app_leave_access` in
[0024_leave_request_access.sql](../apps/common/db/schema/0024_leave_request_access.sql).

## Notifications

| Method and path | Route | Service | Access |
|---|---|---|---|
| `GET /notifications` | [list_notifications](../apps/hrms/api/routes.py#L358) | [notifications.py](../apps/hrms/services/notifications.py) | Own notifications |
| `POST /notifications/{notification_id}/read` | [mark_notification_read](../apps/hrms/api/routes.py#L370) | [notifications.py](../apps/hrms/services/notifications.py) | Own notifications |

The list accepts `unread_only`, `limit` and `offset`.

**Overlap:** the recruitment merge added shared endpoints at `GET /api/v1/notifications/` and
`POST /api/v1/notifications/{notification_id}/read/`, in [apps/core/api/routes.py](../apps/core/api/routes.py).
Their paths, filters and response shapes differ from these. The frontend uses the shared pair.

## Jobs

| Method and path | Route | Service | Access |
|---|---|---|---|
| `POST /leave/jobs/credits` | [routes.py](../apps/hrms/api/routes.py) | [accrual.py](../apps/hrms/services/accrual.py) | `leave.manage` |
| `POST /leave/jobs/year-end` | [trigger_year_end](../apps/hrms/api/routes.py#L388) | [accrual.py](../apps/hrms/services/accrual.py) | `leave.manage` |
| `POST /leave/jobs/escalate` | [trigger_escalation](../apps/hrms/api/routes.py#L421) | [escalation.py](../apps/hrms/services/escalation.py) | `leave.approve` |

- `credits` takes `{"period": "2027-Q1"}`, or `2027-04`, `2027-H1` or `2027` for the other schedules. The period must have started
  within the last year, and its credit day must have come.
- `year-end` takes `{"year": 2026, "with_q1": true}`. `with_q1` also credits the next year's first period, unless the
  credit day is later; then the daily job does it.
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
| 422 | Wrong body format, a value outside its limits, unpaid days that were not accepted, or no approver available |

Lists return a plain array with no total count. Where `limit` is accepted it defaults to 50, with a maximum of 200.

## Tests

[apps/hrms/tests/test_api.py](../apps/hrms/tests/test_api.py) covers the main HTTP workflow.
[apps/hrms/tests/test_protections.py](../apps/hrms/tests/test_protections.py) covers permissions, private
reasons, limits and manager changes. [test_leave_types.py](../apps/hrms/tests/test_leave_types.py) covers birthday leave
and [test_team_visibility.py](../apps/hrms/tests/test_team_visibility.py) covers the team rules.
[test_half_days_and_documents.py](../apps/hrms/tests/test_half_days_and_documents.py) covers half days, the history of a team member
and documents, [test_withdrawals.py](../apps/hrms/tests/test_withdrawals.py) withdrawals,
[test_leave_schedule.py](../apps/hrms/tests/test_leave_schedule.py) the schedules,
[test_leave_request_access.py](../apps/hrms/tests/test_leave_request_access.py) the separate permissions, and
[test_email_answers.py](../apps/hrms/tests/test_email_answers.py) the buttons in emails.
[test_unpaid_and_part_approval.py](../apps/hrms/tests/test_unpaid_and_part_approval.py) covers unpaid days, partial approval and the
approver of a super admin, and [test_added_leave_types.py](../apps/hrms/tests/test_added_leave_types.py) added types and the credit day,
and [test_standard_leave_types.py](../apps/hrms/tests/test_standard_leave_types.py) changing, removing and restoring ordinary leave, birthday and anniversary.

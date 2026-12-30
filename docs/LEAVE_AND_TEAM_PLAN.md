# Plan: team leave visibility, approver emails and two leave types

> **Changed on 30 December 2026:** teammates no longer see each other's leave (`member_leave_view` starts at `none`), and
> only managers and HR see birthdays. Migration `0017`.
>
> **Changed later on 29 December 2026:** Part B no longer applies. Employees cannot request birthday leave; someone with
> `leave.manage` credits it for the exact birthday. See [LEAVE_API.md](LEAVE_API.md#birthday-leave). Migrations `0014`
> to `0016` are now taken, so the one that drops unencrypted columns becomes `0017`.

## Context

- **Team visibility:** managers can see their members' leave, but the rule is fixed in code. Teammates cannot see each
  other's leave at all. You want both to see it, under rules that can change later without new code.
- **Emails:** leave approvers get no emails on staging.
- **Leave types:** all leave is one type. You want `leave` and `birthday`.

| Part | Result |
|---|---|
| A. Emails | Leave emails really leave staging through Brevo's free plan and arrive at tester inboxes |
| B. Leave types | Employees choose `leave` or `birthday` |
| C. Team configuration | Changeable rules for who sees whose leave, and optional leave numbers for each team |

**Skipped, because they are for production:** production server, backup restore test, two-step verification, real
Google and Zoom accounts, Slack, and candidate deletion. Everything needing SRS approval also stays out, including
one person in several teams (ACC-11) and the `team.manage` permission (ACC-9, ACC-10).

**Working method:** new branch `leave-types-and-teams` from `newadds`, left uncommitted for review. Build A, B, then
C, because C must know when to hide the leave type.

## Part A: Emails to leave approvers

The queue, sender, retries and per-minute job already exist (`apps/common/services/delivery.py`, `send_messages`).
`apps/hrms/services/notifications.py` already chooses the right people: the approver on submission, the new approver
after a manager change, HR on escalation, and the applicant after a decision.

### Code changes
1. **Redirect:** new setting `EMAIL_REDIRECT_TO`, a list of tester addresses. When set, `send_email` in `delivery.py`
   sends only to them, removes copied people, and starts the subject with `[For approver@…]`. Copied people are
   listed in the text. The queue keeps the original recipients.
2. **Safety checks:** staging refuses to start with `SMTP_HOST` but no `EMAIL_REDIRECT_TO`. Production refuses to
   start if `EMAIL_REDIRECT_TO` is set. Read the value only in `config/settings/staging.py`, because that file imports
   `production.py`.
3. **Test command:** `send_test_email` sends one fixed message and prints the result.
4. Update `.env.example`, `docs/MESSAGES.md` and `deployment/README.md`.

### What you need to do
1. Create a free Brevo account, wait for sending approval, and verify a sender address.
2. Create an SMTP key. It is a secret, so do not share it in chat.
3. Add these to `/pravi/staging/app-env` in AWS Parameter Store, then re-run the deploy:

```
SMTP_HOST=smtp-relay.brevo.com
SMTP_PORT=587
SMTP_USER=<login shown by Brevo>
SMTP_PASSWORD=<SMTP key>
EMAIL_FROM=Pravi Intranet <verified sender>
EMAIL_REDIRECT_TO=<tester addresses>
```

**Limits:** about 300 emails a day, possibly with a "Sent with Brevo" footer; check their page when signing up.
Recruitment emails are redirected too. Links open only once the frontend is served at the staging address.

## Part B: Leave types

| | `leave` | `birthday` |
|---|---|---|
| Allowance | Existing balance | 1 day per calendar year |
| Uses the leave balance | Yes | **No** |
| When | As today | One working day in the birthday month |
| Approval, escalation, copying colleagues | As today | Same |
| Reason | Required | Optional; saved as "Birthday leave" if empty |
| Unused | Carry-over rules | Lost at year end |
| Rejected, or cancelled before the day | As today | The day can be requested again |

- Without a date of birth on record, the employee gets a clear 422 message asking them to contact HR.
- The backdating limit and overlap check apply to both types. The leave API never returns the date of birth.

**Migration `0012_leave_types`:** `leave_requests.leave_type`, default `leave`; a check that birthday leave is one
day; and a unique index on employee and year for pending or approved birthday requests. Reversing it is refused while
birthday requests exist. Birthday leave gets **no ledger entries**, so credits and expiry are unaffected.

| File in `apps/hrms` | Change |
|---|---|
| `services/leave_rules.py` | The two types and a pure birthday rule |
| `services/requests.py`, `services/approvals.py` | Birthday rule instead of the balance check; no debit or refund |
| `queries/ledger.py` | Pending days count only `leave`, or a pending birthday would lower the usable balance |
| `queries/requests.py` | Save and return `leave_type`; find this year's birthday request |
| `services/notifications.py`, `queries/notifications.py` | Name birthday leave in alerts to the approver, HR and applicant |
| `services/ledger.py`, `api/` | Fields below |

Read the date of birth with `get_record` in `apps/people/queries/employees.py`, which decrypts it.

**API:** `POST /leave/requests` accepts `leave_type`, default `leave`, so existing calls keep working. Lists, details
and approvals return it. `/leave/balance` and `/leave/dashboard` add `birthday_leave` with `available`, `month` and
`status` (`not_used`, `pending`, `approved`, `no_date_of_birth`).

## Part C: Team configuration

### C1. Who can see whose leave

Two rules, each with a company value that any team can replace:

| Rule | Choices | Starting value |
|---|---|---|
| `member_leave_view`: what teammates see | `none` · `today` (who is away today) · `dates` (approved leave: name and dates) · `details` (adds type and pending requests) | **`dates`** |
| `manager_leave_scope`: whose leave a manager sees | `reports` (direct reports) · `team` (reports and the team they manage) · `team_and_below` (adds child teams) | **`team`**, same as today |

What each person sees at the starting values:

| Viewer | Whose leave | Dates | Pending | Type | Past leave | Reason |
|---|---|---|---|---|---|---|
| Employee | Own | Yes | Yes | Yes | Yes | Yes |
| Teammate | Same team | Yes | No | No | No | **Never** |
| Manager | Own team and reports | Yes | Yes | Yes | Yes | Only for requests they approve |
| HR (`leave.manage`) | Everyone | Yes | Yes | Yes | Yes | Yes |

Fixed rules, not settings, because changing them could expose private information:
- Teammates never see reasons, notes or leave that has ended.
- A manager always sees direct reports, because they approve their leave.
- Seeing leave never allows approving it. Approval rules do not change.

| Situation | Result |
|---|---|
| Which team's rule applies | The team of the person **whose leave is shown**, not the viewer's |
| Someone changes team | They see the new team's leave, and lose the old team's, immediately |
| Employee without a team | Sees only their own leave; their manager still sees them |
| Child teams | Not teammates of the parent team, and do not inherit its settings |
| Someone has left | Their leave is hidden from teammates |
| A viewer qualifies in two ways | The wider view applies |

**Changing rules later:** a super admin changes a value through the API and it applies to the next page load. A
completely new kind of rule needs a new choice in one database function, described below.

### C2. Leave numbers for each team (as you chose)

`leave_days_per_quarter`, `leave_carry_limit` and `escalate_after_days` can also differ by team. Changes apply from
the next credit, expiry or escalation check, using the employee's team at that time. Existing ledger entries stay.
`null` means "use the company value"; `0` means zero. Birthday leave is one day in every team.

### C3. Who can change and read settings
Only a super admin can change them. The team's members and manager, HR and `departments.manage` can read them, so
people know which rules apply. Every change is recorded with old and new values.

### C4. API

| Endpoint | Purpose |
|---|---|
| `GET /api/v1/hrms/leave/calendar` | **Changed:** follows the rules, so teammates now appear. Each item adds `leave_type` and `access` (`own`, `teammate`, `manager`, `hr`). Hidden values are `null` |
| `GET /api/v1/hrms/leave/team-today` | **New:** the viewer's team and reports, who is away today, and the return day when they may see dates |
| `GET`, `PATCH /api/v1/people/team-settings/` | **New:** company values. The leave numbers can only be changed in the database today |
| `GET`, `PATCH /api/v1/people/teams/{team_id}/settings/` | **New:** one team's values |

Example change: `{"member_leave_view": "details", "leave_carry_limit": null}`. A team response shows, for each
setting, the value in use, its source (`team` or `company`) and the company value.

`team-today` leaves out people whose leave the viewer may not see, instead of showing them as present.

### C5. Database: migration `0013_team_settings`
1. Add `member_leave_view` and `manager_leave_scope` to `settings`, with the starting values.
2. Create `team_settings`: `team_id` as primary key, the five settings (all optional, each with a check on allowed
   values), `updated_by` and `updated_at`.
3. Add the function `app_visible_leave(from_day, to_day)`. It finds the signed-in user, applies the rules, and returns
   only the allowed rows with hidden values already removed.

**Why a function:** row-level security on `leave_requests` blocks teammates. Opening it to them would expose whole
rows, including reasons. A function can return safe columns only, as `app_on_approved_leave` in migration `0010`
already does. The existing policies stay unchanged.

`deployment/sql/grants.sql` must allow `pravi_app` to run the function, or the calendar fails on staging. The later
migration that drops unencrypted columns becomes `0014`.

### C6. Code changes

| File | Change |
|---|---|
| `hrms/services/calendar.py` | Read from the function inside `rls_context`, replacing the fixed manager check; add `team-today` |
| `people/queries/team_settings.py`, `people/services/team_settings.py` (new) | Read, merge and save settings; permissions; `record_event` for history |
| `people/api/`, `hrms/api/` | New routes and schemas |
| `hrms/queries/settings.py` | One shared query for an employee's three leave numbers |
| `hrms/services/accrual.py` | Each person's own credit and carry limit. A company credit of 0 must no longer stop teams with their own value |
| `hrms/services/escalation.py`, `ledger.py` | The employee's own team values |

Save with the existing `write_transaction`, which shares a lock with credit runs. Do not use `audit_change`; it leaves
out values of fields it does not know.

## Shared updates
- `test_migration_graph.py`: expect `0013` last.
- `seed_demo.py`: one birthday request, one team showing `details`, and one showing `none`.
- Docs: `LEAVE_API.md`, `PEOPLE_API.md`, and `LEAVE_DECISIONS.md`, which still says "Single leave category".

## Verification

Tests use the local scratch database and stand-in mail, never real addresses.

| Part | Must prove |
|---|---|
| A | Only testers receive mail; the subject names the real approver; both safety checks stop startup |
| A | Submitting, reassigning and escalating each produce the right person's email |
| B | Birthday leave never changes the balance on submit, approve or cancel |
| B | Refused: wrong month, second in a year, weekend or holiday, two days, no date of birth. Two requests at once give one |
| C1 | Every member and manager choice returns exactly the right people and fields, for team, company and missing values |
| C1 | Teammates never receive a reason, note, ended leave, or hidden type in any response; other teams see nothing |
| C1 | Changing a rule, a team or a manager takes effect on the next request |
| C2 | Teams get their own credit, carry limit and escalation; running a credit twice adds nothing |
| C3 | Only a super admin can write; bad values are refused; changes are recorded |
| All | Everything works as the restricted role `pravi_app` (`test_database_roles.py`), and jobs as `pravi_jobs` |

1. Run the full suite in parallel. The existing 477 tests must pass, apart from the expected latest migration and
   added response fields.
2. Run migrations forward, back and forward, and the production settings check.
3. Repeat the speed check for the calendar with a large made-up team.
4. After you merge and add the Brevo values, on staging:
   - Run `docker exec pravi-jobs-1 python manage.py send_test_email`, then submit leave as a demo employee. The
     approver's email should reach the tester inbox within about two minutes.
   - Approve that leave, then open the calendar as a teammate: name and dates only. Open it as the manager: type too.
   - Set that team to `none` and reload as the teammate: the leave is gone. Clear the setting and it returns.
   - Approve a birthday leave and check that the balance did not change.

**Before going live:** tell staff that teammates will see their approved leave dates.

**To undo:** set the company's `member_leave_view` to `none` to hide leave from teammates at once. Remove `SMTP_HOST`
to stop emails.

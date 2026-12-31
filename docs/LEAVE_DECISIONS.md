# Pravi Leave Management — Ambiguous Rules & Suggested Decisions

> **Purpose:** Review and confirm these open product/business rules before Phase 1–4 implementation in `apps/hrms/`.
> **Baseline:** `0001_initial.sql`, `0002_departments_and_audit.sql`, `docs/LEAVE_HANDOFF.md`, and **Pravi Intranet PRD v2 (28 Dec 2026)**.

---

## 0. Confirmed by PRD v2 (No Longer Ambiguous)
- **Leave types:** `leave`, `birthday` and wedding `anniversary`, and since 30 December 2026 the ones that someone with `leave.types`
  adds. That is a super admin, or whoever they give it to. Each added type has its own days, schedule and balance.
  Birthday and anniversary days are given automatically on the date itself, once a year, with no effect on the balance. On a
  weekend or holiday there is no day off that year. See [LEAVE_API.md](LEAVE_API.md#birthday-leave). No type is fixed: every one can be
  changed and removed, and birthday and anniversary can be given on a day of the month instead. See [LEAVE_API.md](LEAVE_API.md#leave-types).
- **Visibility:** employees see only their own leave. Managers see their team and direct reports, and
  `leave.requests` sees everyone. On the dashboard everyone sees everyone's birthdays and anniversaries, never the year. Decided on 30 December 2026; it replaces teammates seeing approved dates. A super admin
  can open leave, but not birthdays, to teammates for the company or a team. See [LEAVE_API.md](LEAVE_API.md#who-sees-whose-leave).
- **Entitlement & carry-forward (H3, A4):** 7 days each quarter to start with, up to 14 days carry over, excess expires. HR and super admins change the number and the schedule (monthly, quarterly, half-yearly or yearly) in the leave policy, and the day it is added, from the 1st to the 28th. A super admin can set other numbers for a team.
- **Unpaid leave:** days above the balance can be asked for and count as unpaid. The applicant agrees when sending. Decided on
  30 December 2026; it replaces refusing such requests, in 1.1 below.
- **Partial approval:** the approver can approve one run of days inside a request, and says why the others are refused.
- **Leave of a super admin** needs no approval. It counts at once, the days come off the balance, and nobody gets a message. They can
  withdraw it themselves before it starts. It replaces 3.2 below for super admins. Nobody else decides their own leave.
- **Holidays & corrections (H6):** Holidays are changed with `holidays.manage` (admins, HR, super admins), for this year and the next. Balance corrections need `leave.manage`, and show who made them and why.
- **Approval & escalation (H4):** Manager approves; escalates to HR (`leave.approve`) if manager is on leave or misses the `settings.escalate_after_days` (default 2 working days) deadline. Self-approval is always forbidden. *(Note: PRD v2 flags MJ confirmation for H4 HR approval.)*
- **Notifications (H7, H8):** Apply notifies manager; decision notifies applicant; chosen CC people get both; HR is not auto-copied. Portal + Email + Slack DM; alerts never carry private notes, the type of leave or PII.
- **Authorization (A6):** Check `user_permissions`, never role names. Seeing requests (`leave.requests`), deciding them
  (`leave.approve`) and changing balances (`leave.manage`) are separate, decided on 30 December 2026. Where older text below
  says that `leave.manage` sees or decides requests, these replace it. See [LEAVE_API.md](LEAVE_API.md#permissions).
- **Emails to the approver** have Approve and Reject buttons, decided on 30 December 2026. Reject asks for the reason in the intranet.
- **Documents** can only be added while sending the request.

---

## 1. Balance, Credits & Carry-Forward

### 1.1 Pending leave reservation & negative balance
- **Context:** `leave_requests` are `pending` before approval; `leave_entries` only debits `leave_taken` upon approval.
- **Ambiguity:** Should a new application reserve `pending` days (blocking `requested > available - pending`), or check only `available`? Can a leave request ever drive balance below `0`?
- **Suggested Decision:**
  - **Reserve pending days** on submission: block if `requested_days > (available_balance - pending_days)`.
  - **Disallow negative balance** via leave requests (only `leave.manage` manual `correction` entries may create a negative balance if ever needed).
  - Re-check `available_balance >= requested_days` atomically on approval while locking the employee row (`FOR UPDATE`).
- **Your Decision:** `[ ] Approve suggested` / `[ ] Override: ___________________`

### 1.2 Half-day / partial-day leave
- **Context:** `leave_requests.days` is `numeric(6, 2)` and `leave_entries.days` is `numeric(7, 2)`.
- **Ambiguity:** Should v1 support half-day (`0.5`) leave applications or full working days only?
- **Suggested Decision:**
  - **Full working days only in v1** (whole integers `1.00, 2.00, ...`), while keeping `Decimal` / `numeric` arithmetic so half-days can be enabled later without schema changes.
- **Decision (30 December 2026):** half days are supported. The request says first or second half, without exact times, for a single day, and counts as `0.5`. Since 31 December 2026 longer leave can also start at midday on its first day and end at midday on its last. Birthday leave stays a full day. See [Leave requests](LEAVE_API.md#leave-requests).

### 1.3 Mid-quarter joiners (quarterly credit proration)
- **Context:** Default credit is `settings.leave_days_per_quarter` (`7` days/quarter) with `period = YYYY-Qn`.
- **Ambiguity:** Do employees who join mid-quarter receive the full 7 days or a prorated amount? What about employees whose `left_on` is before the quarter starts?
- **Suggested Decision:**
  - **Full `leave_days_per_quarter` (7 days)** for any active employee (`users.is_active = true`, `joined_on <= quarter_end`, and `left_on IS NULL OR left_on >= quarter_start`). No proration in v1 unless HR specifies a proration formula.
- **Decision (30 December 2026):** nothing is given until the next credit, on any schedule. HR can add days by hand.

### 1.4 Year-end carry-forward & expiry timing
- **Context:** `LEAVE_HANDOFF.md` states: *"Apply expiry before the Q1 credit. Example: 20 remaining becomes 14 carried plus 7 new = 21."* `leave_entries` forbids `days = 0`.
- **Ambiguity:** On what exact date/time (`Asia/Kolkata`) does year-end expiry evaluate, and what happens if balance is `<= carry_limit` (or negative)?
- **Suggested Decision:**
  - Evaluate closing balance for year `YYYY` using all entries up to `YYYY-12-31 23:59:59 Asia/Kolkata` (run on/after `YYYY+1-01-01 00:00 Asia/Kolkata` before Q1 credit).
  - If `closing_balance > settings.leave_carry_limit`, insert `year_end_expiry` with `period = 'YYYY'` and `days = carry_limit - closing_balance` (negative).
  - If `closing_balance <= carry_limit` (including `<= 0`), **skip** inserting a `year_end_expiry` row (since `0` is disallowed by DB constraint).
- **Your Decision:** `[ ] Approve suggested` / `[ ] Override: ___________________`

---

## 2. Cancellation & Ledger Reversal

### 2.1 Who can cancel an already-approved leave request?
- **Context:** `leave_requests.status` allows `approved -> cancelled`, and `LEAVE_HANDOFF.md` requires idempotent cancellation compensation without deleting rows.
- **Ambiguity:** Can an employee cancel their own `approved` leave, or only `pending`? What if the leave has already started or ended?
- **Suggested Decision:**
  - **`pending`:** Applicant or `leave.manage` can cancel anytime.
  - **`approved`:** Applicant can cancel **only before `from_day`** (`from_day > today_ist`); `leave.manage` can cancel anytime (including in-progress/retroactive emergencies).
  - **`rejected` / `cancelled`:** Terminal — cannot be cancelled again (idempotent/409 conflict).
- **Decision (30 December 2026):** withdrawing approved leave before it starts needs the approver's agreement. Once it has started, only someone with `leave.approve` can take it back. See [LEAVE_API.md](LEAVE_API.md#leave-requests).

### 2.2 Accounting entry for reversing an approved leave on cancellation
- **Context:** `0001_initial.sql` enforces `leave_taken` MUST have `days < 0`. Only `correction` allows positive `days` (`period IS NULL`, `request_id` nullable).
- **Ambiguity:** How should approved-leave cancellation restore the employee's balance?
- **Suggested Decision:**
  - Insert a single append-only `leave_entries` row with `kind = 'correction'`, `days = +request.days`, `request_id = request.id`, `note = 'Cancellation reversal'`, `created_by = actor.id`.
  - Guarantee idempotency via `SELECT ... FOR UPDATE` on the `leave_requests` row (only transition `approved -> cancelled` once) plus checking no reversal entry exists for that `request_id`.
- **Your Decision:** `[ ] Approve suggested` / `[ ] Override: ___________________`

### 2.3 Rejection & cancellation reason requirement
- **Context:** `leave_requests.decision_note` is nullable in `0001_initial.sql`.
- **Ambiguity:** Is a reason mandatory when rejecting or cancelling?
- **Suggested Decision:**
  - **Mandatory** on `reject` (non-blank `decision_note`).
  - **Optional** on `cancel` (recorded in `audit_events` metadata as boolean `has_note` — never storing free-text reason in `audit_events`).
- **Your Decision:** `[ ] Approve suggested` / `[ ] Override: ___________________`

---

## 3. Approvers, Manager Absence & Escalation

### 3.1 Definition of "manager is away"
- **Context:** `LEAVE_HANDOFF.md`: *"Manager decides; escalate to HR if manager is away or after the configured working-day deadline (default 2)."*
- **Ambiguity:** When does a manager count as "away"?
- **Suggested Decision:**
  - A manager is considered away if **any** of the following is true at submission or escalation sweep:
    1. Manager's `users.is_active = false` or `employees.left_on < today_ist`.
    2. Manager has an `approved` leave request covering `today_ist` (at submission time, or throughout the escalation check).
  - When away at submission, create the request with `approver_id = manager.id` (preserving reporting hierarchy) and **immediately set `escalated_at = now()`** so HR (`leave.manage`) can act right away.
- **Your Decision:** `[ ] Approve suggested` / `[ ] Override: ___________________`

### 3.2 Employees with no `manager_id` (`employees.manager_id IS NULL`)
- **Context:** `leave_requests.approver_id` is `NOT NULL` and `CHECK (approver_id <> employee_id)`. Top-level employees or newly seeded employees may have `manager_id = NULL`.
- **Ambiguity:** Who is assigned as `approver_id` if `employees.manager_id IS NULL`?
- **Suggested Decision:**
  - Fallback chain (excluding the applicant):
    1. `departments.head_id` (if employee's team belongs to a department with an active head `<> employee_id`).
    2. Otherwise, first active user with `leave.manage` who has an `employees.id <> employee_id` (and mark `escalated_at = now()` so any `leave.manage` HR/Super Admin can decide).
    3. If no eligible non-self approver exists at all, reject with `422` asking HR/Admin to assign a manager.
- **Your Decision:** `[ ] Approve suggested` / `[ ] Override: ___________________`

### 3.3 HR (`leave.manage`) intervention scope
- **Context:** `permissions` description for `leave.manage` is *"Manage holidays, corrections, and escalated leave"*.
- **Ambiguity:** Can a user with `leave.manage` approve/reject **any** pending request, or **only** escalated requests?
- **Suggested Decision:**
  - `leave.manage` can decide requests where `escalated_at IS NOT NULL` (either due to 2-working-day SLA or manager absence) — **never** their own request. Normal non-escalated requests wait for the direct manager.
- **Your Decision:** `[ ] Approve suggested` / `[ ] Override: ___________________`

### 3.4 Working-day escalation deadline calculation
- **Context:** `settings.escalate_after_days` defaults to `2` (working days, `Asia/Kolkata`).
- **Ambiguity:** How are the 2 working days counted from `requested_at`?
- **Suggested Decision:**
  - Convert `requested_at` and `now` to `Asia/Kolkata` calendar dates.
  - Count full IST working days strictly after `requested_at`'s IST date up to and including `now`'s IST date, excluding weekends (Sat/Sun) and `holidays`.
  - Escalate when `elapsed_working_days >= settings.escalate_after_days` (e.g., submitted Monday → escalates Wednesday; submitted Friday → Sat/Sun excluded → escalates Tuesday).
- **Your Decision:** `[ ] Approve suggested` / `[ ] Override: ___________________`

---

## 4. Holidays & Past/Future Dates

### 4.1 Applying for past dates
- **Context:** Employees sometimes apply retroactively (e.g., emergency/sick leave), or systems restrict backdated applications.
- **Ambiguity:** Are backdated leave requests allowed?
- **Suggested Decision:**
  - Allow up to **7 calendar days** in the past (or any date within the current open leave year — confirm preference), while still rejecting requests in a closed/expired previous leave year (`year < current_year_ist` once year-end processed) unless submitted/corrected by `leave.manage`.
- **Your Decision:** `[ ] Approve suggested` / `[ ] Override: ___________________`

### 4.2 Holiday changes after leave submission/approval
- **Context:** `holidays` can be added, edited, or deleted by `leave.manage`.
- **Ambiguity:** If a holiday is added or removed after a request was submitted/approved, does `leave_requests.days` change?
- **Suggested Decision:**
  - **Keep existing requests immutable** (`leave_requests.days` and posted `leave_taken` ledger entries do not auto-mutate when `holidays` change). If an adjustment is needed, `leave.manage` uses an explicit `correction` entry or cancels & re-submits.
- **Your Decision:** `[ ] Approve suggested` / `[ ] Override: ___________________`

---

## 5. Notifications, Outbox & Schema Coordination

### 5.1 Escalation notification recipients
- **Context:** `LEAVE_HANDOFF.md` specifies: *"Applying notifies the manager; decisions notify the applicant. Only the applicant's chosen CC people receive both messages. HR is not automatically copied."*
- **Ambiguity:** When a request **escalates** (due to manager absence or 2-day SLA), who should be notified?
- **Suggested Decision:**
  - Notify all active users holding `leave.manage` (for action), plus the original assigned manager and applicant (informational). Do **not** include private `reason` or `decision_note` in the notification title/body.
- **Your Decision:** `[ ] Approve suggested` / `[ ] Override: ___________________`

### 5.2 Shared `email_outbox` & Slack delivery contract
- **Context:** `email_outbox.channel` allows `'email'` and `'slack'`, and `to_email` is `NOT NULL`. Shared delivery worker/API is pending.
- **Ambiguity:** What exact `to_email`, `subject`, `body`, and `data` JSON structure should leave write for `channel = 'slack'` and `channel = 'email'`?
- **Suggested Decision:**
  - Write transactional `notifications` rows immediately in Phase 3, and write `email_outbox` rows (`channel IN ('email', 'slack')`, `to_email = recipient.email`, `application_id = NULL`, deterministic `dedupe_key = "leave:{request_id}:{event}:{channel}:{user_id}"`, safe metadata in `data` with no private notes) once the shared-platform developer confirms the outbox payload schema.
- **Your Decision:** `[ ] Approve suggested` / `[ ] Override: ___________________`

### 5.3 Migration `0003` & `/api/v1/hrms/` mount coordination
- **Context:** `0002` is used by `0002_departments_and_audit.sql`.
- **Ambiguity:** Confirm `0003_leave_constraints.sql` (unique `leave_taken` per `request_id`, append-only `leave_entries` trigger, escalation/calendar indexes) and `/api/v1/hrms/` mount in `apps/core/api/urls.py` won't collide with parallel recruitment/shared work.
- **Suggested Decision:**
  - Reserve `0003_leave_constraints` and `/api/v1/hrms/` in coordination with the shared-platform developer; keep all leave code inside `apps/hrms/`.
- **Your Decision:** `[ ] Approve suggested` / `[ ] Override: ___________________`

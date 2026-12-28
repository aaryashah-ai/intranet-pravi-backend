# Pravi Intranet — Leave Management Implementation Plan (`leavefeat`)

> **Branch:** `leavefeat` (fast-forwarded to `origin/main` at `8468415`: *"Align backend with updated PRD and add leave handoff"*)
> **Source baseline:** PRD H1–H8 and A4 (product commit `4376fa6`), [docs/LEAVE_HANDOFF.md](docs/LEAVE_HANDOFF.md), [docs/DEVELOPMENT_PLAN.md](docs/DEVELOPMENT_PLAN.md), [apps/common/db/schema/0001_initial.sql](apps/common/db/schema/0001_initial.sql), and [apps/common/db/schema/0002_departments_and_audit.sql](apps/common/db/schema/0002_departments_and_audit.sql).
> **Status:** Planning only — no feature code written yet. Every phase below ends with tests, a review summary, and waits for user approval before the next phase begins.

---

## 1. Repository State & Inspection Summary

### 1.1 Updated repo baseline (`8468415`)
- **Stack:** Python 3.13 target, Django `6.1.4`, Django Ninja `1.8.0`, PostgreSQL 17, `psycopg[binary]>=3.2`, `python-dotenv>=1.0`, `pytest-django`, `pytest-cov`.
- **Persistence:** Raw parameterized SQL via `apps.common.db.queries` (`fetch_all`, `fetch_one`, `execute`). **No Django ORM models for business tables.**
- **Migrations:** Numbered raw SQL files under `apps/common/db/schema/` executed by Django `RunPython` migrations under `apps/common/db/migrations/`:
  - `0001_initial.sql` — core tables, leave tables, permissions seed, singleton `settings` row.
  - `0002_departments_and_audit.sql` — `departments`, `teams.department_id`, `teams.is_active`, `jobs.department_id`, `departments.manage` permission, and immutable `audit_events` trigger (`BEFORE UPDATE OR DELETE OR TRUNCATE`).
  - **Rule:** Never edit `0001` or `0002`. Coordinate any new migration (`0003_...sql`) before merging. Note that `0001_initial.py` splits SQL naively on `;`, whereas PL/pgSQL `$$...$$` triggers/functions require a dollar-quote-aware splitter (or separate `cursor.execute()` call).
- **Shared auth & permissions already implemented:**
  - `apps/common/authentication.py`: `AuthenticatedUser(id, email, name, role, permissions)` resolved by `authenticate_development_request` using `X-Dev-User-ID` (gated by `DEV_AUTH_ENABLED`, enabled only in dev/test; production Google sign-in is pending shared Phase 6).
  - `apps/common/authorization.py`: `has_permission(user, key)` and `require_permission(user, key)` (raises `HttpError(403, "Permission denied")`). **Per-user `user_permissions` rows are strictly authoritative** (`create_account()` seeds defaults from `permissions.default_roles`).
  - `apps/common/queries/users.py`: `get_active_user_with_permissions(user_id)`.
  - `apps/common/services/accounts.py`: account creation, permission toggling, deactivation (raises `ninja.errors.HttpError` directly, uses `transaction.atomic()`, `SELECT ... FOR UPDATE`, and `record_event`).
- **Shared audit already implemented:**
  - `apps/common/services/audit.py`: `record_event(*, actor_id, action, entity, entity_id, old_value, new_value)` inserts into append-only `audit_events`. **Never store names, emails, phone numbers, or leave reasons in `old_value` / `new_value`.**
- **API & URL mounting:**
  - `config/urls.py` mounts `apps/core/api/urls.py` at `/api/v1/`.
  - `api` uses `auth=authenticate_development_request` globally; docs at `/api/v1/docs`.
  - Currently only `GET /api/v1/health/` (public) and authenticated system routes exist. `apps/hrms/` is **not** mounted yet and **not** in `INSTALLED_APPS`.
- **Testing & CI:**
  - `config/settings/test.py` uses isolated PostgreSQL test DB (`test_pravi_intranet`), `DEV_AUTH_ENABLED = True`.
  - `pytest.ini` sets `DJANGO_SETTINGS_MODULE = config.settings.test`, `testpaths = apps`.
  - `.github/workflows/backend-tests.yml` runs on Postgres 17 + Python 3.13: `manage.py check`, `migrate`, `migrate database_schema zero`, `migrate`, and `pytest --cov=... --cov-fail-under=90`.
- **Timezone:** `TIME_ZONE = "UTC"`, `USE_TZ = True`. Store all timestamps in UTC (`timestamptz`) and evaluate local dates, quarters, leave years, weekends, holidays, and escalation working-day counts in **`Asia/Kolkata`**.

### 1.2 Workspace & environment gaps
- This workspace (`c:\Users\Parv Shah\Desktop\Pravi\leave`) contains **only** `intranet-pravi-backend`. The sibling `frontend` folder, Stitch Leave designs, `../../docs/docs/prd.md`, and `../../docs/pravi-schema.md` are outside this workspace and are not readable here.
- Local Python is `3.12.2` without a `.venv` yet; `Django`, `django-ninja`, `psycopg`, and `pytest-django`/`pytest-cov` need to be installed in a virtual environment (and PostgreSQL 17 running locally) before executing DB integration tests.

---

## 2. Ownership, Boundaries & Hard Constraints

Per `docs/LEAVE_HANDOFF.md`:

| Area | Rule |
| --- | --- |
| Owned directories | `apps/hrms/api/`, `apps/hrms/queries/`, `apps/hrms/services/`, `apps/hrms/tests/` (plus `apps/hrms/apps.py` & management commands if added). |
| Shared code | Reuse `request.auth` (`AuthenticatedUser`), `apps.common.authorization`, `apps.common.db.queries`, `apps.common.services.audit.record_event`. Do **not** build a second login or duplicate account/org services. Coordinate edits to `apps/core/api/urls.py`, `config/settings/base.py`, `.github/workflows/backend-tests.yml`, and shared employee/team/department services. |
| Identity | Never accept `actor_id`, `employee_id` (as caller identity), `role`, or `decided_by` from request payloads. Resolve `employees.id` strictly from `request.auth.id` (`users.id`). User IDs and employee IDs are distinct. |
| Manager role | Manager status is a **reporting relationship** (`employees.manager_id`), not an assignable user role. |
| Permissions | `people.manage` = employee admin; `departments.manage` = departments & teams; `leave.manage` = HR leave admin. |
| Self-approval | Unconditionally forbidden — even for HR, Admin, and Super Admin. |
| Audit privacy | Log IDs, statuses, dates, and numeric metadata only. **No names, email, phone, or leave reasons** in `audit_events`. |
| Outbox & external sends | Shared delivery worker/API is pending. Agree on outbox interface before implementing email/Slack sending. **Never make external network calls inside DB transactions.** |
| Personal data protection | Calendar and team-list responses must **not** leak personal employee fields (`phone`, `personal_email`, `date_of_birth`, `address`, emergency contacts) or private leave reasons to unauthorized viewers. |
| Errors | Follow existing convention: raise `ninja.errors.HttpError(status_code, message)`. |
| Delivery discipline | Implement one phase at a time with tests and a review summary; **wait for user approval** before starting the next phase. Do not push automatically. |

---

## 3. Existing Database Schema Audit (Leave-Relevant Tables)

All tables below already exist in `0001_initial.sql` and `0002_departments_and_audit.sql`:

| Table | Key columns & existing constraints |
| --- | --- |
| `users` | `id`, `email` (CI unique), `name`, `role`, `is_active`, `created_at` |
| `permissions` / `user_permissions` | Already seeded with `leave.manage` (`default_roles = ["hr", "super_admin"]`, *"Manage holidays, corrections, and escalated leave"*). `user_permissions` is strictly authoritative. |
| `departments` | `id`, `name` (CI unique), `head_id`, `is_active` (added in `0002`) |
| `teams` | `id`, `name`, `manager_id`, `parent_team_id`, `department_id NOT NULL`, `is_active` |
| `employees` | `id`, `user_id UNIQUE`, `job_title`, `team_id`, `manager_id` (`<> id`), `joined_on`, `left_on` (`>= joined_on`), plus PII fields that must be excluded from team/calendar projections |
| `settings` | Singleton row: `leave_days_per_quarter = 7`, `leave_carry_limit = 14`, `escalate_after_days = 2` |
| `holidays` | `id`, `day date UNIQUE`, `name text` |
| `leave_requests` | `id`, `employee_id`, `from_day`, `to_day`, `days numeric(6,2) > 0`, `reason`, `status` (`pending`, `approved`, `rejected`, `cancelled`), `approver_id NOT NULL` (`<> employee_id`), `escalated_at`, `decided_by`, `decision_note`, `requested_at`, `decided_at` (with decision-field check constraint). **One leave category** (no `leave_type` column). |
| `leave_request_cc` | `id`, `leave_request_id`, `employee_id` (`UNIQUE (leave_request_id, employee_id)`) |
| `leave_entries` | `id`, `employee_id`, `days numeric(7,2) <> 0`, `kind` (`quarter_credit`, `leave_taken`, `year_end_expiry`, `correction`), `period`, `request_id`, `note`, `created_by`, `created_at`. Constraints enforce period shape (`YYYY-Qn` / `YYYY` / `NULL`), sign rules (`quarter_credit > 0`, `leave_taken < 0`, `year_end_expiry < 0`, `correction <> 0`), and unique partial indexes for `(employee_id, period)` on `quarter_credit` and `year_end_expiry`. |
| `notifications` | `id`, `user_id`, `kind`, `title`, `link`, `read_at`, `created_at` |
| `email_outbox` | `id`, `dedupe_key UNIQUE`, `application_id` (nullable), `created_by`, `channel` (`email` / `slack`), `to_email`, `cc_emails`, `template_id`, `subject`, `body`, `data`, `status`, `attempts`, `last_error`, `created_at`, `sent_at` |
| `audit_events` | Immutable append-only audit log (`UPDATE`/`DELETE`/`TRUNCATE` blocked by `0002` trigger) |

---

## 4. Proposed Additive Migration (`0003_leave_constraints.sql`)

**Coordinate number `0003` with the recruitment/shared-platform developer before merging.** Keep changes minimal, additive, and reversible (with `0003_leave_constraints_down.sql` and a dollar-quote-aware `0003_leave_constraints.py`):

1. **Duplicate `leave_taken` guard:**
   ```sql
   CREATE UNIQUE INDEX leave_entries_one_taken_per_request_uq
       ON leave_entries (request_id)
       WHERE kind = 'leave_taken' AND request_id IS NOT NULL;
   ```
2. **Append-only trigger on `leave_entries`:**
   `BEFORE UPDATE OR DELETE OR TRUNCATE ON leave_entries` raising an exception (matching `prevent_audit_mutation()` in `0002`).
3. **Query & escalation indexes on `leave_requests`:**
   - `(requested_at) WHERE status = 'pending' AND escalated_at IS NULL` (escalation sweep)
   - `(escalated_at) WHERE status = 'pending' AND escalated_at IS NOT NULL` (HR escalated queue)
   - `(status, from_day, to_day)` (calendar & overlap checks)
4. **Optional idempotency guard for cancellation reversal (decide in policy review):**
   If cancellation reversal uses `kind = 'correction'` linked to `request_id`, enforce exact-once reversal via `SELECT ... FOR UPDATE` + status transition check (`approved -> cancelled`) + checking whether a reversal audit/entry already exists (avoiding a unique index that would block legitimate future manual corrections on the same `request_id` — or add a nullable `reversal_of_entry_id uuid` / boolean flag if agreed).
5. **Note on `email_outbox` for Slack notifications:**
   `email_outbox.channel` already allows `'slack'`, and `to_email` is `NOT NULL` — coordinate with the shared-platform developer on what identifier goes into `to_email` (e.g., user email for Slack lookup) and confirm the shared outbox payload contract before implementing delivery adapters.

---

## 5. Leave Business Rules (Authoritative Backend Logic)

- **Single leave category:** No leave-type table or selector.
- **Policy values read from singleton `settings` row** (never hardcoded):
  - `leave_days_per_quarter` (default `7`, i.e., `28`/year)
  - `leave_carry_limit` (default `14`)
  - `escalate_after_days` (default `2` working days)
- **Quarter & year-end cycle (`Asia/Kolkata`):**
  - Leave year: `Jan 1` – `Dec 31`.
  - Quarterly credit: `kind = 'quarter_credit'`, `period = 'YYYY-Qn'`, `days = +settings.leave_days_per_quarter`. Unique index + `ON CONFLICT DO NOTHING` makes reruns idempotent.
  - Year-end expiry **before** Q1 credit: `kind = 'year_end_expiry'`, `period = 'YYYY'` (for the closing year). If closing balance `> leave_carry_limit`, insert `days = leave_carry_limit - closing_balance` (negative). **Skip insert when excess is `0`** (table forbids `days = 0`).
  - Example: Dec 31 balance = `20`, carry limit = `14` → insert `year_end_expiry` of `-6` for `YYYY` (balance `14`) → insert Q1 `quarter_credit` of `+7` for `(YYYY+1)-Q1` (balance `21`).
- **Authoritative balance:** Always `SUM(leave_entries.days)` — never a mutable balance column.
- **Ledger immutability:** Corrections append `kind = 'correction'` (`period = NULL`, non-zero signed `days`, mandatory `note`, `created_by = request.auth.id`). Never update or delete rows in `leave_entries` or `leave_requests`.
- **Concurrency:** Always acquire `SELECT id FROM employees WHERE id = %s FOR UPDATE` before checking and deducting balance (so concurrent approvals for the same employee cannot double-spend the balance), and lock `leave_requests` row `FOR UPDATE` on approve/reject/cancel.
- **Working-day calculation (`Asia/Kolkata`):**
  - Exclude Saturday/Sunday and rows from shared `holidays` table (PRD specifies 10 holidays/year).
  - Return full itemized breakdown (calendar days, working days, weekends, weekday holidays, weekend-overlapping holidays).
  - Never trust a working-day count submitted by the frontend.
- **Overlapping request validation:** Reject new submissions that overlap any existing `pending` or `approved` request for the same employee (`from_a <= to_b AND from_b <= to_a`).
- **Status transitions:**
  - `pending` → `approved` | `rejected` | `cancelled`
  - `approved` → `cancelled` (per confirmed cancellation policy; idempotent reversal)
  - `rejected` and `cancelled` are terminal.
- **Approval & escalation rules:**
  - Default `approver_id` = applicant's `employees.manager_id`.
  - Self-approval strictly forbidden (`approver_id <> employee_id` in DB and actor check in service, even for HR / Super Admin).
  - Escalate to HR (`leave.manage`) if manager is away (inactive / on approved leave overlapping submission date) **or** after `settings.escalate_after_days` IST working days without a decision (excluding weekends and holidays).
  - Record `escalated_at` (idempotent; never re-escalate) and record actual `decided_by` (`users.id`).
- **Visibility & privacy:**
  - Applicant sees their own requests, balances, and ledger entries.
  - Direct managers see their direct reports' requests and team calendar (no personal fields like phone/DOB/address/emergency contact).
  - `leave.manage` sees administrative queues, escalated requests, all balances/ledgers, holiday management, and corrections.
  - Other viewers / calendar peers do **not** receive private leave `reason` or `decision_note`.
- **Notifications (transactional DB writes, NO external sends inside DB transactions):**
  - On submit: notify assigned manager (or HR if escalated immediately due to manager absence) + applicant's chosen `leave_request_cc` recipients **only**. HR is **not** automatically copied.
  - On decision (approve/reject/cancel): notify applicant + `leave_request_cc` recipients **only**.
  - On escalation: notify active `leave.manage` users + original manager + applicant (confirm exact recipient list before Phase 4).
  - Write both portal (`notifications`) and outbox (`email_outbox` for `email`/`slack` once contract is agreed) inside the same transaction with deterministic unique `dedupe_key` (e.g., `leave:{request_id}:{event}:{channel}:{recipient_user_id}`).
  - **Keep private notes (`reason`, `decision_note`) out of alerts/notification titles.**

---

## 6. Target Module Structure (`apps/hrms/`)

```text
apps/hrms/
  apps.py                      # HrmsConfig (register in config/settings/base.py)
  api/
    __init__.py
    routes.py                  # Ninja Router mounted at /api/v1/hrms/ (coordinated)
    schemas.py                 # Typed request/response Pydantic/Ninja schemas
  queries/
    __init__.py
    settings.py                # Read leave policy from singleton settings
    employees.py               # Read employees/managers/leave.manage recipients (no PII leaks)
    holidays.py                # Parameterized CRUD for shared holidays
    requests.py                # Create/list/get/lock/overlap/queue/calendar SQL
    ledger.py                  # Read entries, SUM balance, append-only inserts
    notifications.py           # In-app notifications & deduped outbox inserts
  services/
    __init__.py
    leave_rules.py             # Pure IST working-day, quarter/year, carry-expiry, transition, authz rules
    holidays.py                # Holiday management + audit
    calendar.py                # Working-day preview & privacy-safe team/org calendar
    ledger.py                  # Balance query + append-only corrections + audit
    accrual.py                 # Idempotent quarterly credit & year-end expiry (expiry before Q1)
    requests.py                # Submit & cancel workflows (locking, overlap, audit, notifications)
    approvals.py               # Approve & reject workflows (locking, balance debit, audit, notifications)
    escalation.py              # Manager-absence + working-day SLA escalation sweep
    notifications.py           # Transactional notifications + outbox helper (no private notes)
  management/
    commands/
      credit_quarterly_leave.py   # --period YYYY-Qn
      process_leave_year_end.py   # --year YYYY (expiry then optional Q1 credit)
      escalate_pending_leave.py   # IST working-day escalation sweep
  tests/
    __init__.py
    conftest.py                # Seeded users, permissions, dept/team, employees, managers, holidays
    test_leave_rules.py        # Pure unit tests (no DB required)
    test_holidays.py           # Holiday CRUD, permissions, audit privacy
    test_ledger_and_accrual.py # Immutability, idempotent credits/expiry, carry limit, corrections
    test_requests_approvals.py # Apply, overlap, self-approval denial, approve/reject/cancel, concurrency
    test_escalation.py         # Working-day deadline, manager absence, idempotency
    test_calendar_access.py    # Ownership, team scope, PII/reason redaction
    test_notifications.py      # CC rules, HR not copied, outbox dedupe, no private notes
    test_api.py                # End-to-end HTTP tests via /api/v1/hrms/
```

---

## 7. Planned API Endpoints (Mounted at `/api/v1/hrms/`)

Coordinate mounting in `apps/core/api/urls.py` with the shared-platform developer.

| Group | Method & Path | Authorization |
| --- | --- | --- |
| Policy | `GET /api/v1/hrms/leave/settings` | Authenticated |
| Balance | `GET /api/v1/hrms/leave/balance` | Own balance; `?employee_id=` requires `leave.manage` |
| Preview | `POST /api/v1/hrms/leave/calculate-days` | Authenticated |
| Dashboard | `GET /api/v1/hrms/leave/dashboard` | Authenticated employee |
| Requests | `GET /api/v1/hrms/leave/requests` | Own requests (`?scope=all` requires `leave.manage`) |
| Requests | `POST /api/v1/hrms/leave/requests` | Authenticated employee (identity from `request.auth`) |
| Requests | `GET /api/v1/hrms/leave/requests/{id}` | Applicant, assigned manager, CC recipient, or `leave.manage` |
| Requests | `POST /api/v1/hrms/leave/requests/{id}/cancel` | Applicant (per policy) or `leave.manage` |
| Approvals | `GET /api/v1/hrms/leave/approvals` | Direct manager (own queue) or `leave.manage` (escalated/all) |
| Approvals | `GET /api/v1/hrms/leave/approvals/{id}` | Assigned manager or `leave.manage` |
| Approvals | `POST /api/v1/hrms/leave/approvals/{id}/approve` | Assigned manager or eligible `leave.manage` (never self) |
| Approvals | `POST /api/v1/hrms/leave/approvals/{id}/reject` | Assigned manager or eligible `leave.manage` (never self) |
| Ledger | `GET /api/v1/hrms/leave/ledger` | Own ledger; `?employee_id=` requires `leave.manage` |
| Ledger | `POST /api/v1/hrms/leave/ledger/corrections` | `leave.manage` |
| Calendar | `GET /api/v1/hrms/leave/calendar` | Authenticated (team/org view, no PII, reasons redacted) |
| Holidays | `GET /api/v1/hrms/holidays` | Authenticated |
| Holidays | `POST /api/v1/hrms/holidays` | `leave.manage` |
| Holidays | `PATCH /api/v1/hrms/holidays/{id}` | `leave.manage` |
| Holidays | `DELETE /api/v1/hrms/holidays/{id}` | `leave.manage` |
| Notifications | `GET /api/v1/hrms/notifications` | Own notifications |
| Notifications | `POST /api/v1/hrms/notifications/{id}/read` | Own notification |
| Jobs | `POST /api/v1/hrms/leave/jobs/quarterly-credits` | `leave.manage` |
| Jobs | `POST /api/v1/hrms/leave/jobs/year-end` | `leave.manage` |
| Jobs | `POST /api/v1/hrms/leave/jobs/escalate` | `leave.manage` |

---

## 8. Phased Delivery Plan (Approval Gate After Each Phase)

Each phase ships with tests and a review summary, then **waits for user approval** before starting the next phase.

### Phase 0 — Environment, Policy Confirmation & Coordination
- Confirm open policy decisions (Section 9) before locking edge-case behavior.
- Confirm migration number `0003`, `/api/v1/hrms/` mount point, and `email_outbox` Slack/email payload contract with the recruitment/shared-platform developer.
- Set up local Python `.venv` (`requirements-dev.txt`) and local PostgreSQL 17 so `manage.py check`, migrations, and `pytest` run cleanly.

### Phase 1 — Migration `0003`, Pure Rules, Holidays & Ledger Foundation
- Add `apps/common/db/schema/0003_leave_constraints.sql`, `_down.sql`, and `0003_leave_constraints.py` (with dollar-quote-aware SQL splitter).
- Add `apps/hrms/apps.py` and `apps/hrms/services/leave_rules.py` (IST date math, working days, weekends/holidays, quarter/year parsing, carry-expiry, status transitions, permission checks).
- Add `queries/settings.py`, `queries/employees.py`, `queries/holidays.py`, `queries/ledger.py`.
- Add `services/holidays.py`, `services/ledger.py` (SUM balance + append-only corrections + audit), `services/accrual.py` (idempotent quarterly credit + year-end expiry before Q1 credit, skipping zero expiry).
- **Tests:** `test_leave_rules.py`, `test_holidays.py`, `test_ledger_and_accrual.py` (including DB immutability trigger, repeated accrual/expiry, carry-limit `20 -> 14 + 7 = 21`, zero-expiry skip, migration up/down/up).
- **Gate:** Review summary + approval.

### Phase 2 — Leave Requests, Approvals, Concurrency & Cancellation
- Add `queries/requests.py`, `services/requests.py`, `services/approvals.py`.
- Implement employee-row locking (`FOR UPDATE`) and request-row locking (`FOR UPDATE`).
- Enforce overlap checks, working-day recalculation on backend, balance check, unconditional self-approval denial (even for HR/super_admin), CC list validation, terminal status enforcement, idempotent repeated decisions, idempotent cancellation compensation, and privacy-safe `audit_events`.
- **Tests:** `test_requests_approvals.py` including true multi-connection PostgreSQL concurrency test (two concurrent approvals cannot spend the same balance), self-approval denial across roles, repeated approve/reject/cancel, and audit payload privacy checks.
- **Gate:** Review summary + approval.

### Phase 3 — Escalation, Calendar & Notifications
- Add `services/escalation.py` (manager-away / inactive check + IST working-day SLA against `settings.escalate_after_days`, `escalated_at`, idempotent re-runs).
- Add `services/calendar.py` (working-day preview, team/org calendar with strict PII & reason redaction).
- Add `queries/notifications.py` & `services/notifications.py` (transactional portal `notifications` + deduped `email_outbox` entries; manager on apply, applicant on decision, chosen CC on both, HR **not** auto-copied, no private notes in alerts, no external sends inside transactions).
- Add management commands (`credit_quarterly_leave`, `process_leave_year_end`, `escalate_pending_leave`) + document cron schedules in `apps/hrms/README.md`.
- **Tests:** `test_escalation.py`, `test_calendar_access.py`, `test_notifications.py`.
- **Gate:** Review summary + approval.

### Phase 4 — HTTP API Router, Mounting & End-to-End API Tests
- Add `apps/hrms/api/schemas.py` and `apps/hrms/api/routes.py` returning a Ninja `router`.
- Coordinate registering `apps.hrms.apps.HrmsConfig` in `config/settings/base.py`, mounting `/api/v1/hrms/` in `apps/core/api/urls.py`, and adding `apps.hrms` modules to CI coverage (`--cov-fail-under=90`) in `.github/workflows/backend-tests.yml`.
- **Tests:** `test_api.py` covering every route, 401/403/404/409/422 responses, client-supplied actor/employee spoofing ignored, OpenAPI schema smoke check.
- **Gate:** Review summary + approval.

### Phase 5 — Shared Auth/Org Integration & Frontend Integration (Pending Dependencies)
- Integrate against finished shared Employee/Department/Team APIs and Google sign-in session middleware once shipped by the recruitment/shared-platform developer.
- Once the `frontend` repo and Stitch Leave Management designs are added to the workspace:
  - Inspect Next.js setup, shell, design tokens, API client, and Stitch screens.
  - Add typed leave API client + TanStack Query hooks.
  - Build Stitch-matched routes: `/leave`, `/leave/apply`, `/leave/my-requests`, `/leave/requests/[id]`, `/leave/approvals`, `/leave/approvals/[id]`, `/leave/calendar`, `/leave/holidays`, `/leave/ledger`.
  - Verify responsive desktop/tablet/mobile layouts, accessibility, TypeScript checks, lint, and production build.
- **Gate:** Staging H1–H8 acceptance sign-off required before marking Leave complete.

---

## 9. Policy Decisions Required Before Shipping Affected Cases

Explicitly flagged by `docs/LEAVE_HANDOFF.md` and current schema:

1. **Partial / half-day leave:** `days` is `numeric(6,2)`. Support whole working days only initially, or half-days?
2. **Joining mid-quarter:** Do mid-quarter joiners receive the full `leave_days_per_quarter` (7) or prorated credits?
3. **Negative balances & pending reservation:** Can an employee submit/approve leave that drives balance `< 0`? Does submission check against `SUM(ledger)` or `SUM(ledger) - pending_days`?
4. **Cancellation policy:** Who may cancel an `approved` request (employee before `from_day`, or only `leave.manage`), and confirm reversal uses a positive `correction` entry referencing `request_id` (since `leave_taken` must be `< 0`)?
5. **Manager absence definition:** Does "manager is away" check (a) manager has an `approved` leave overlapping submission date, (b) `users.is_active = false` / `employees.left_on < today_ist`, or (c) both?
6. **Top-level / no-manager employees:** `leave_requests.approver_id` is `NOT NULL` and `<> employee_id`. Who is the default approver when `employees.manager_id IS NULL` (e.g., department head or designated HR/super admin)?
7. **HR (`leave.manage`) intervention scope:** Can `leave.manage` decide **only** escalated/manager-absent requests, or any pending request?
8. **Holiday edits after submission:** If a holiday is added/changed/deleted after a request is submitted or approved, should `leave_requests.days` stay locked or be flagged/recalculated?
9. **Rejection / cancellation reason:** Mandatory or optional?
10. **Shared outbox contract:** Confirm exact `email_outbox` format for `channel='slack'` (since `to_email` is `NOT NULL`), `email_templates` keys, and escalation notification recipients.
11. **Migration & mounting coordination:** Confirm `0003` migration slot and `/api/v1/hrms/` mount in `apps/core/api/urls.py`.

---

## 10. Acceptance Test Matrix (from `LEAVE_HANDOFF.md`)

Every item below will run against isolated PostgreSQL (`test_pravi_intranet`):

- [ ] Applicant ownership & direct-manager team access (plus denial for unrelated employees/managers)
- [ ] Unconditional self-approval denial (employee, manager, HR, admin, super_admin)
- [ ] Manager absence triggers escalation to HR
- [ ] Working-day escalation deadline (`settings.escalate_after_days`, excluding weekends & holidays in `Asia/Kolkata`) + idempotency
- [ ] Weekends & shared holiday calendar exclusion (including holiday falling on a weekend)
- [ ] Quarter boundaries (`YYYY-Q1..Q4`) and year boundaries (`Dec 31` / `Jan 1` IST vs UTC timestamps)
- [ ] Repeated accrual (`quarter_credit`) idempotency
- [ ] Year-end carry expiry (`20 -> 14 carried + 7 Q1 = 21`), expiry before Q1 credit, zero-expiry skip, repeated expiry idempotency
- [ ] Concurrent approvals against the same balance (locked employee row prevents double-spend)
- [ ] Repeated approve/reject/cancel requests (no duplicate `leave_taken` or double reversal)
- [ ] Immutable ledger enforcement (DB rejects `UPDATE`/`DELETE`/`TRUNCATE` on `leave_entries`) + append-only `correction` entries
- [ ] Audit log privacy (no names, emails, phones, or leave reasons in `audit_events`)
- [ ] Notification targeting: manager on apply, applicant on decision, chosen CC on both, HR **not** auto-copied
- [ ] Outbox deduplication on retries (unique `dedupe_key`) & no private notes in alerts
- [ ] No personal employee fields (`phone`, `personal_email`, `date_of_birth`, `address`, emergency contacts) leaked in calendar/team-list responses
- [ ] Migration `0003` apply, rollback, and reapply cleanly
- [ ] Staging H1–H8 acceptance (required before calling leave complete)

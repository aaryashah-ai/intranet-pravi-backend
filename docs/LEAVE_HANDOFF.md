# Leave management handoff

Source: PRD H1-H8 and A4 at product commit `4376fa6`. Leave is product version 2;
parallel development is possible while recruitment ships first. This document defines
ownership and requirements, not implemented leave behavior.

## Ownership and interfaces

- Own `apps/hrms/api/`, `queries/`, `services/` and `tests/` for leave, holidays and balances.
- Use `request.auth` (`AuthenticatedUser`) and shared permission checks. Never accept an
  actor ID or deciding user from a request payload. Obtain employees.id by users.id;
  user IDs and employee IDs are distinct. Manager status is a reporting relationship,
  not an assignable user role.
- Use `apps.common.db.queries` with bound parameters and `transaction.atomic` for workflows.
  No business ORM models. Read shared employees/teams/departments; coordinate edits to
  their services with the recruitment/shared-platform developer.
- `people.manage` controls employee administration; `departments.manage` controls both
  departments and teams. `leave.manage` controls HR leave administration. Managers use
  their direct reporting relationship for team approval, with self-approval forbidden.
- Use `apps.common.services.audit.record_event` inside each mutation transaction. Pass
  IDs, status and numeric metadata; do not persist names, email, phone or leave reasons
  in the permanent audit payload. Audit rows cannot be updated, deleted or truncated.
- Return a Ninja `router`; coordinate its `/api/v1/hrms/` mount in `apps/core/api/urls.py`.
  That router has not been implemented or mounted yet. Reuse shared auth, not a second login.
- Coordinate numbered SQL migrations before merging. Migration 0002 belongs to the
  department/audit update and 0003 to Google authentication. Do not edit applied migrations.
  Phase 2 people/organization APIs use those existing tables and add no migration.
  Migration 0004 belongs to recruitment intake (private resume bytes, consent receipts,
  abuse protection and nullable actors for anonymous history). Migration 0005 belongs to
  review/screening (command receipts, notification deduplication, move ordering and automatic
  assignment actors). Migration 0006 belongs to interview scheduling history, form snapshots,
  skip decision reasons and additional answers. Migration 0007 joins recruitment with
  the independent 0003_leave_constraints branch. Coordinate 0008 onward.
  Staff mutations must still supply their authenticated actor; null is only for anonymous intake.
- Existing tables: employees, teams, departments, holidays, leave_requests,
  leave_request_cc, leave_entries, settings, notifications, email_outbox and audit_events.
  Shared email/portal queue helpers now exist in `apps.common.queries.messaging` and
  `apps.common.services.messaging`; see `REVIEW_AND_SCREENING_API.md`. Use stable event/recipient
  dedupe keys and queue inside the leave transaction. Transport workers and Slack delivery
  are still pending. External sends must not happen inside DB transactions.

## Required behavior

- One leave category. Credit 7 days per quarter by default (28 per year); Jan 1 carry
  limit defaults to 14. Apply expiry before the Q1 credit. Example: 20 remaining becomes
  14 carried plus 7 new = 21. Read configurable values from the singleton settings row.
- Credits use kind=quarter_credit with period YYYY-Qn; expiry uses year_end_expiry with
  period YYYY. Database uniqueness prevents duplicate quarterly credits and yearly expiry.
  Skip a zero expiry because leave_entries requires nonzero days.
- Balance is SUM(leave_entries.days), never a mutable balance column. Corrections append
  entries with an actor and reason. Lock the employee when checking and deducting balance
  so concurrent approvals cannot spend the same balance. Cancellation compensation must
  be idempotent. Do not delete ledger entries or requests.
- Count working days excluding weekends and the shared holiday calendar. PRD specifies
  10 holidays per year. Validate dates and overlapping requests. Confirm policy for
  partial days, joining mid-quarter, negative balances and cancellation before those cases ship.
- Manager decides; escalate to HR if manager is away or after the configured working-day
  deadline (default 2). Track escalated_at and the actual deciding user. A manager cannot
  approve their own leave; enforce this even for HR and super admins.
- Applicant sees their own records; managers see their team calendar and applicable
  requests; administrative access requires leave.manage. Personal employee fields must
  not leak through calendar or team-list responses.
- Applying notifies the manager; decisions notify the applicant. Only the applicant's
  chosen CC people receive both messages. HR is not automatically copied. Portal and
  Slack notifications accompany events. Use unique dedupe keys and transactional outbox
  writes; test retries without duplicate messages. Keep private notes out of alerts.
- Store times in UTC and evaluate local dates/working days in Asia/Kolkata.

## Acceptance tests

Cover ownership and team access, self-approval denial, manager absence, working-day
escalation, weekends/holidays, quarter and year boundaries, repeated accrual, carry expiry,
concurrent approvals, repeated decisions/cancellation, immutable ledger corrections,
CC recipients and deduplicated outbox events. Use PostgreSQL and an isolated test database.

## Dependencies and delivery

Employee/organization APIs are available under `/api/v1/people/`; see PEOPLE_API.md.
Use `/employees/me/` to resolve the current employee and `/direct-reports/` for a manager's
active reports. `/directory/` gives leave administrators active work records without
personal fields. Google session authentication is
implemented; company OAuth credentials and live acceptance are pending (see GOOGLE_AUTH.md).
The development identity header has been removed; use a test-created session in automated
tests, or configured Google login locally. Migration 0003 is reserved for Google authentication.
Department and team APIs are available. People/organization services acquire the shared
people graph lock before row locks; do not call those mutation services while holding
leave balance row locks. Keep leave transactions scoped to their own workflows.
Start leave services with test fixtures, then integrate against the documented APIs.
Deliver one phase with tests and a review summary, and wait for user approval before
starting another phase. Staging H1-H8 acceptance is required before calling leave complete.

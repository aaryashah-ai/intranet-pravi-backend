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
  department/audit update. Do not edit 0001 or 0002 after they have been applied.
- Existing tables: employees, teams, departments, holidays, leave_requests,
  leave_request_cc, leave_entries, settings, notifications, email_outbox and audit_events.
  Shared message queuing/delivery APIs are pending; agree on the outbox interface before
  implementing email or Slack delivery. External sends must not happen inside DB transactions.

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

Employee/organization APIs and real Google sign-in are pending shared work. Department
columns are already in the migration chain; no department HTTP API exists yet. Start leave
services with seeded employees and test fixtures, then integrate against the agreed APIs.
Deliver one phase with tests and a review summary, and wait for user approval before
starting another phase. Staging H1-H8 acceptance is required before calling leave complete.

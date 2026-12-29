# Backend delivery and ownership

Product baseline: product repository commit `4376fa6`, reviewed 28 December 2026.
In this workspace the current PRD is `../../docs/docs/prd.md` and schema is
`../../docs/pravi-schema.md`. Those files belong to the separate product repository.
The older schema files at the workspace root are historical references.

## Current checkpoint

Phase 0 provides Django/Ninja, PostgreSQL, versioned SQL, tests and CI.
Phase 1 originally provided development identity, current-user lookup, per-user permission checks,
account service operations, audited grants and revocations, and deactivation rules.
The department update adds the database structure and a permission, with integration tests.
Local verification: 36 tests passed, 95.27% coverage across the checked modules, Django
system checks passed, and migrations 0001 and 0002 are applied to local PostgreSQL.

The current authentication phase replaces the development header with company Google
Workspace login, one-use callback state, permanent subject binding, backend sessions,
CSRF-protected logout and an offline first-super-admin command. This team owns backend
code only; the frontend developer owns sign-in screens and browser integration against
the documented endpoints. See `GOOGLE_AUTH.md` for setup and validation limitations.
Authentication verification: 88 tests passed with 98.10% coverage across the checked
modules; migration 0003 is applied to local PostgreSQL. Live Google acceptance is pending.
Local OAuth credentials and the `praviresearch.com` company domain are configured in
the ignored backend environment. Initial admin provisioning and real browser sign-in
remain required for live acceptance; rotate the client secret shared in chat.
Phase 2 now provides account/permission HTTP endpoints, department/team administration,
scoped employee records, assignment selectors and reporting APIs under `/api/v1/people/`.
Team department moves include their subtree; reporting changes reject loops, including
concurrent changes. All mutations and privacy-filtered audit events commit together.
Local verification: 130 tests passed, 98.63% coverage across the checked modules, and
Django system checks passed. No migration beyond 0003 is required for Phase 2.
The API and ownership contract is `PEOPLE_API.md`. Frontend work, live Google sign-in,
employee document storage, production deployment and staging acceptance remain separate.
Passing local tests does not meet staging acceptance.

## Next phases (approval required at each boundary)

Phase 3 was approved and implemented. It provides jobs, tracking channels,
public intake, scoped application search and private resume retrieval. The contract and
deployment dependencies are in `RECRUITMENT_API.md`. Migration 0004 adds transactional
resume bytes, per-application consent receipts/notice archives and intake abuse protection;
anonymous audit/stage actors are nullable, without impersonating a staff user.
Public intake remains disabled until a real bot widget and approved consent are configured.
Google live acceptance remains a separate environment dependency.
Recruitment verification: 81 tests passed with 99.81% coverage across `apps.recruitment`;
OpenAPI multipart schema and Django checks passed, and migration 0004 is applied locally.
The complete backend regression run passed: 211 tests, 99.05% coverage across the checked
modules, including 81 recruitment tests. That was the Phase 3 local completion checkpoint.

Phase 4 was subsequently approved. It implements main/helper configuration, automatic
intake assignment, atomic pool splits, owned review decisions, complete job-move history,
screening calls/pay privacy, callback queues, CSV/XLSX imports, editable rejection templates,
manual rejection email queueing and scoped portal notifications. Migration 0005 is applied
locally. See `REVIEW_AND_SCREENING_API.md`. Concurrent/retry verification is part of the
phase regression suite. External transport delivery is still Phase 6; email API responses
report queued, not sent. This was the Phase 4 approval checkpoint.
Phase 4 local verification: 284 backend tests passed with 98.89% coverage across the
checked modules. Tests cover ownership, pay/role restrictions, retries, transaction
rollback, imports, message snapshots, and real PostgreSQL races for decisions, calls,
manual rejection queueing, reminders and role changes. OpenAPI and Django checks passed.
Phase 5 was approved and is now implemented and locally verified. Its API contract is
`INTERVIEWS_AND_FEEDBACK_API.md`. It provides one/two-person panels, sequential scheduling,
saved round/form snapshots, reschedule/cancellation history, shared feedback, confidential
manager access and revocation, super admin skip decisions, additional answers, daily
working-day reminder queues and explicit hiring decisions. Queries, business logic and
HTTP schemas/routes remain separate. The owner confirmed that all feedback skips require
a super admin decision, including when the legacy automatic-approval setting is false.
Migration 0006 is applied to local PostgreSQL; its reverse migration protects new history.
Final verification: 328 backend tests passed with 98.77% coverage across the checked
modules, including real PostgreSQL races for booking, rescheduling and feedback submission.
The regression suite also checks adjacent booking precision, permission changes, private
feedback access, retries, transaction rollback, reminder suppression and immutable answers.
Django checks, migration checks, OpenAPI response privacy and whitespace checks passed.
Frontend is unchanged. External email/Slack delivery remains Phase 6. Passing local tests
does not replace staging acceptance.

Phase 6, interview calendar part, is implemented and tested against fake providers only:
Google Calendar events, Meet and Zoom links (migration 0008, `INTERVIEW_CALENDAR.md`).
Company credentials and the live acceptance test are still required.

Only the rest of Phase 6 remains in this backend delivery plan. Wait for user approval before starting it.

2. Shared people and organization APIs (implemented and locally verified): employee records needed by reviewers/interviewers
   and leave, departments and teams (A2, A6, A8). Reject hierarchy loops; enforce matching
   parent/child departments; moving a parent requires a consistent subtree decision.
   New jobs and new team assignments must use active departments. Retired records stay
   readable. Audit mutations without personal details.
3. Recruitment jobs and intake (R3-R5, R7; implemented, local checkpoint): jobs require department_id; tracking channels;
   private resume upload and validated public applications; department candidate filter.
4. Review and screening (R8-R10, R21-R24; implemented and locally verified): assignment, review decisions, role-move history,
   import, restricted call details, manual rejection emails.
5. Interviews and feedback (R11-R20; implemented and locally verified): panel access, one form per interview, confidential
   access, additional answers, scheduling gates, skip decisions and reminders.
6. Production integration and acceptance: live company Google sign-in acceptance (R2),
   integration credentials, Calendar/Meet/Zoom, email/Slack delivery, home counts, retention,
   production deployment and staging acceptance. Sign-in must be verified before real-user access.

Each phase includes permission-denied cases, success paths and relevant transaction,
duplicate-request and concurrency checks. Report results and wait for user approval
before starting the next phase. Do not publish or push automatically.

## Two developers

Recruitment developer owns `apps/recruitment/` and shared identity, people/organization,
audit, message delivery infrastructure and their API mounting. Leave developer owns
`apps/hrms/` and leave-specific tests. The detailed handoff is `LEAVE_HANDOFF.md`.
Both can work in parallel on branches, with the shared interfaces agreed first.
Shared people/organization APIs are available for the leave developer. Live authentication
configuration remains a dependency for browser integration; leave services can use automated
fixtures and the interfaces documented in `PEOPLE_API.md` now. This team owns backend code only.

## Decisions needed before affected recruitment features

- Product schema still leaves hiring-manager cardinality and record retention open.
- Resolved: all feedback skips require super admin approval; automatic approval is disabled.
- Duplicate destination applications return a generic 409 without disclosing another
  application's ID. HR resolves the conflict through its authorized list; frontend copy can be refined.
- Final rejection template copy and legal consent wording remain product decisions.

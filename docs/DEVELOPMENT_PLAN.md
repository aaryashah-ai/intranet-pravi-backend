# Backend delivery and ownership

Product baseline: product repository commit `4376fa6`, reviewed 28 December 2026.
In this workspace the current PRD is `../../docs/docs/prd.md` and schema is
`../../docs/pravi-schema.md`. Those files belong to the separate product repository.
The older schema files at the workspace root are historical references.

## Current checkpoint

Phase 0 provides Django/Ninja, PostgreSQL, versioned SQL, tests and CI.
Phase 1 provides development identity, current-user lookup, per-user permission checks,
account service operations, audited grants and revocations, and deactivation rules.
The department update adds the database structure and a permission, with integration tests.
Local verification: 36 tests passed, 95.27% coverage across the checked modules, Django
system checks passed, and migrations 0001 and 0002 are applied to local PostgreSQL.

These are local foundations. Google sign-in, account HTTP endpoints, department/team CRUD,
employee services, production deployment and staging acceptance are not complete.
The dev UUID header is not a production sign-in mechanism. Passing local tests does not
meet the PRD's staging acceptance requirements.

## Next phases (approval required at each boundary)

2. Shared people and organization APIs: employee records needed by reviewers/interviewers
   and leave, departments and teams (A2, A6, A8). Reject hierarchy loops; enforce matching
   parent/child departments; moving a parent requires a consistent subtree decision.
   New jobs and new team assignments must use active departments. Retired records stay
   readable. Audit mutations without personal details.
3. Recruitment jobs and intake (R3-R5, R7): jobs require department_id; tracking channels;
   private resume upload and validated public applications; department candidate filter.
4. Review and screening (R8-R10, R21-R24): assignment, review decisions, role-move history,
   import, restricted call details, manual rejection emails.
5. Interviews and feedback (R11-R20): panel access, one form per interview, confidential
   access, additional answers, scheduling gates, skip decisions and reminders.
6. Production integration and acceptance: company Google sign-in (R2), integration
   credentials, Calendar/Meet/Zoom, email/Slack delivery, home counts, retention, production
   deployment and staging acceptance. Sign-in must be completed before any real-user access.

Each phase includes permission-denied cases, success paths and relevant transaction,
duplicate-request and concurrency checks. Report results and wait for user approval
before starting the next phase. Do not publish or push automatically.

## Two developers

Recruitment developer owns `apps/recruitment/` and shared identity, people/organization,
audit, message delivery infrastructure and their API mounting. Leave developer owns
`apps/hrms/` and leave-specific tests. The detailed handoff is `LEAVE_HANDOFF.md`.
Both can work in parallel on branches, with the shared interfaces agreed first.
Shared APIs and production authentication are still dependencies, so leave is not yet
ready for frontend integration against a finished shared backend.

## Decisions needed before affected recruitment features

- Product schema still leaves hiring-manager cardinality and record retention open.
- The PRD says only super admins decide skips, but settings allow automatic skip approval
  when skip_needs_approval is false. Resolve before implementing skip decisions.
- Decide the user message when a candidate is moved to a job they already applied for.
- Final rejection template copy and legal consent wording remain product decisions.

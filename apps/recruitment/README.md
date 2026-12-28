# Recruitment domain

Keep request/response schemas and routes in `api/`, parameterized SQL in `queries/`, and
transactional workflow rules in `services/`. Add schema changes under
`apps/common/db/schema/` with a new numbered SQL file and Django migration. Add authorization
tests with each feature; candidate access must be enforced in the SQL read path and service.

Use the current product PRD at `../../../docs/docs/prd.md` (product commit `4376fa6`).
Jobs require a department; candidate department filters join applications to jobs.
Only active departments are selectable for new jobs. Department/team administration
uses `departments.manage`, independently of `people.manage`.
See [the shared delivery plan](../../docs/DEVELOPMENT_PLAN.md) before starting a phase.

Phase 3 implements jobs, three tracking channels, scoped candidate reads, public intake
and private resumes. See `backend/docs/RECRUITMENT_API.md` for the complete contract,
configuration, migration 0004 and acceptance dependencies.

Phase 4 adds reviewer configuration/assignment, review decisions, job-move history,
pay-protected HR screening, imports, rejection templates and durable message queueing.
See `backend/docs/REVIEW_AND_SCREENING_API.md`; migration 0005 belongs to this phase.
Phase 5 adds interview scheduling/history, panel and confidential feedback access,
super admin skip decisions, additional answers and daily feedback reminder queues.
See `backend/docs/INTERVIEWS_AND_FEEDBACK_API.md`; migration 0006 belongs to this phase.
Calendar/Meet/Zoom provisioning and external delivery remain Phase 6.

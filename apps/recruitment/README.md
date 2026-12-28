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

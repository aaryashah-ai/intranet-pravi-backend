# Recruitment domain

Keep request/response schemas and routes in `api/`, parameterized SQL in `queries/`, and
transactional workflow rules in `services/`. Add schema changes under
`apps/common/db/schema/` with a new numbered SQL file and Django migration. Add authorization
tests with each feature; candidate access must be enforced in the SQL read path and service.

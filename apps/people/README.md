# Shared people and organization

This backend module owns account administration, employee records, departments and teams.
Recruitment and leave both consume this data. It uses the existing business schema and
Google session authentication; it introduces no new migration or login method.

- `api/`: strict request/response schemas and HTTP routes mounted at `/api/v1/people/`.
- `queries/`: bound-parameter SQL. Column identifiers come only from fixed code constants.
- `services/`: permissions, reporting rules, transactions and audit metadata.
- `tests/`: API authorization, privacy, rollback, hierarchy and PostgreSQL concurrency tests.

The HTTP contract and operational behavior are in [PEOPLE_API.md](../../docs/PEOPLE_API.md).
Retire departments/teams and deactivate users; no hard-delete API is provided. Account
email is fixed after creation through these endpoints; changing a Google identity is not
a profile-edit operation.

Organization and account mutations share the transaction-level people graph lock. Keep
using these services for reporting changes, including from future import/hiring workflows.
Do not implement a second employee or department source in recruitment or HRMS.

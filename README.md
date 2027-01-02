# Pravi Intranet API
hi
Python 3.13, Django, Django Ninja, and PostgreSQL 17. Business schema is versioned raw SQL under
`apps/common/db/schema/`; application data access uses parameterized SQL, not Django ORM models.
Settings are split by environment; production does not use a checked-in secret or debug mode. The
API is versioned under `/api/v1/`.

## Local setup

1. Copy `.env.example` to `.env` and replace the local secret and database password.
2. From the project root, start PostgreSQL 17 with `docker compose up -d db`.
3. Create and activate a virtual environment, then install `requirements.txt`.
4. Development settings load `.env`; run `python manage.py migrate` and
   `python manage.py runserver`.

Health check: `GET /api/v1/health/`. OpenAPI docs: `/api/v1/docs`.

## Tests

Install the test tools into the active virtual environment with
`python -m pip install -r requirements-dev.txt`. Start the local PostgreSQL service, then run
`python -m pytest`. Tests use `config.settings.test` and Django creates an isolated
`test_pravi_intranet` database; the configured PostgreSQL user must be allowed to create test
databases. To include coverage, run `python -m pytest --cov=apps --cov=config --cov-report=term-missing`.
Test settings read database environment variables directly. For the root Compose database
in PowerShell, set `DB_PORT=55432` and `DB_PASSWORD` to the local Compose password in your
shell before running pytest; the development `.env` loader is not used by test settings.

## Module boundaries

- `config/`: Django settings, deployment entry points, and top-level URL mounting.
- `apps/common/`: infrastructure shared across domains (middleware and DB conventions).
- `apps/core/`: health and other platform endpoints.
- `apps/recruitment/`, `apps/hrms/`: separate business domains.
- Inside a domain, `api/` handles HTTP, `schemas.py` validates payloads, `queries/` contains
  parameterized SQL, and `services/` applies business rules and transactions. The SQL migration
  files define persistence; Django ORM models are not the business data access path.

The complete initial database schema is `apps/common/db/schema/0001_initial.sql`. Its reverse
file is destructive and is for development reset only. Django's default auth user/admin apps are
not installed, so there is no competing `auth_user` table; the schema's `users` table is the
account source of truth. `GET /api/v1/me/` requires a server-side Google login session.
The development identity header has been removed. Follow [Google sign-in setup](docs/GOOGLE_AUTH.md)
to configure the company Workspace domain, OAuth credentials and first super admin.
[Sign-in with Microsoft](docs/MICROSOFT_AUTH.md) is optional.
The schema document still has explicit open
choices; use the current product repository at `../docs/pravi-schema.md` and
`../docs/docs/prd.md` before implementing those workflows.

## Department update and work split

Migration `0002_departments_and_audit` adds departments, required job/team department links,
team retirement and `departments.manage`. Run `python manage.py migrate` to apply it.
Existing jobs/teams, if any, are preserved in a retired `Unassigned (migration)` department;
assign their real department before using department filters operationally. Existing
permission grants are preserved; an authorized account manager must grant the new power
to existing accounts. Newly created admins and super admins receive it by default.

The migration also makes audit history append-only in PostgreSQL. Default permission
grants, subsequent grant/revoke changes and account deactivation now record audit metadata.
A role decides what an account can do; only a super admin gives additional access. See [people](docs/PEOPLE_API.md).

See [data protection](docs/DATA_PROTECTION.md) for encryption keys, database roles and scheduled cleanup.
See [the delivery plan](docs/DEVELOPMENT_PLAN.md) for the current checkpoint and phase gates,
and [the leave handoff](docs/LEAVE_HANDOFF.md) for parallel development responsibilities.

## People and organization APIs

`/api/v1/people/` provides account/permission administration, departments, teams, scoped
employee profiles, assignment selectors and reporting relationships. Follow the
[people API contract](docs/PEOPLE_API.md) for payloads, privacy rules and examples.
This phase adds no migration beyond 0003. Use the configured Google session and CSRF token;
the backend has no development login bypass. Frontend implementation belongs to its owner.

## Recruitment jobs and intake

Phase 3 adds `/api/v1/recruitment/` staff APIs and `/api/v1/careers/` public job/application
APIs. See [the recruitment API contract](docs/RECRUITMENT_API.md) for fields, permissions,
resume privacy, Turnstile/consent setup and operational limits. Apply migration 0004.
Public submissions fail closed until bot protection and an approved consent notice are
configured. Private resume bytes are transactional PostgreSQL data and have no media URL.

## Review and screening

Phase 5 adds interview scheduling/history, saved round forms, confidential feedback,
super admin skip approvals, separate additional answers and daily reminder queues.
Apply migration 0006 and see `docs/INTERVIEWS_AND_FEEDBACK_API.md`. Calendar/Meet/Zoom
booking needs migration 0008, company credentials and `python manage.py sync_interviews` every
minute; see `docs/INTERVIEW_CALENDAR.md`. External message delivery remains Phase 6 work.

Phase 4 adds reviewer configuration/assignment, owned review decisions, job-move history,
HR-only screening writes, pay-protected call reads, CSV/XLSX imports, rejection templates,
explicit rejection email queueing and portal notifications. Apply migration 0005 and follow
[the workflow API contract](docs/REVIEW_AND_SCREENING_API.md). Schedule
`python manage.py remind_overdue_reviews` for overdue reminders. Emails are durably queued;
external delivery is a later integration phase. No rejection email is automatic.

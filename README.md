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
account source of truth. `GET /api/v1/me/` is protected by an explicitly enabled local-only
`X-Dev-User-ID` identity header; it is disabled whenever Django debug mode is off. Google
sign-in/session integration remains a later feature. The schema document still has explicit open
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
`calls.log` requires `pay.view`; revoke call logging before revoking pay access.

See [the delivery plan](docs/DEVELOPMENT_PLAN.md) for the current checkpoint and phase gates,
and [the leave handoff](docs/LEAVE_HANDOFF.md) for parallel development responsibilities.

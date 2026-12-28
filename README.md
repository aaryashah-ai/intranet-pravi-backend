# Pravi Intranet API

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
account source of truth. Google sign-in/session-to-user integration is a later feature. The schema
document still has explicit open choices; see the top of `pravi-schema.md` before implementing
those workflows.

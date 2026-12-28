import pytest
from django.db import DatabaseError, IntegrityError, transaction

from apps.common.db.queries import execute, fetch_one
from apps.common.tests.test_account_services import insert_actor


@pytest.mark.django_db
def test_department_names_unique_ignoring_case():
    execute("INSERT INTO departments (name) VALUES (%s)", ("Engineering",))
    with pytest.raises(IntegrityError), transaction.atomic():
        execute("INSERT INTO departments (name) VALUES (%s)", ("engineering",))


@pytest.mark.django_db
def test_team_requires_department_and_blocks_department_deletion():
    department = fetch_one("INSERT INTO departments (name) VALUES ('Engineering') RETURNING id")
    with pytest.raises(IntegrityError), transaction.atomic():
        execute("INSERT INTO teams (name) VALUES ('Missing department')")
    execute("INSERT INTO teams (name, department_id) VALUES (%s, %s)", ("Platform", department["id"]))
    with pytest.raises(IntegrityError), transaction.atomic():
        execute("DELETE FROM departments WHERE id = %s", (department["id"],))


@pytest.mark.django_db
def test_job_requires_department_and_blocks_department_deletion():
    actor = insert_actor(role="hr", permissions=set())
    department = fetch_one("INSERT INTO departments (name) VALUES ('Engineering') RETURNING id")
    sql = """INSERT INTO jobs (slug, title, location, description, created_by, department_id)
             VALUES ('engineer', 'Engineer', 'Office', 'Build things', %s, %s)"""
    with pytest.raises(IntegrityError), transaction.atomic():
        execute(sql, (actor.id, None))
    execute(sql, (actor.id, department["id"]))
    with pytest.raises(IntegrityError), transaction.atomic():
        execute("DELETE FROM departments WHERE id = %s", (department["id"],))


@pytest.mark.django_db
@pytest.mark.parametrize("sql", [
    "UPDATE audit_events SET action = 'changed'",
    "DELETE FROM audit_events",
    "TRUNCATE audit_events",
])
def test_audit_history_cannot_be_rewritten(sql):
    with pytest.raises(DatabaseError, match="append-only"), transaction.atomic():
        execute(sql)


@pytest.mark.django_db
def test_department_migration_preserves_legacy_rows_and_reverses():
    """Exercise upgrade/reverse in an isolated schema, never against application tables."""
    from pathlib import Path
    from uuid import uuid4

    from django.db import connection

    schema_dir = Path(__file__).resolve().parents[1] / "db" / "schema"
    schema_name = "migration_test_" + uuid4().hex
    with connection.cursor() as cursor:
        cursor.execute(f'CREATE SCHEMA "{schema_name}"')
        cursor.execute(f'SET LOCAL search_path TO "{schema_name}", public')
        cursor.execute((schema_dir / "0001_initial.sql").read_text(encoding="utf-8"))
        user = fetch_one("INSERT INTO users (email, name, role) VALUES ('old@example.test', 'Old', 'hr') RETURNING id")
        team = fetch_one("INSERT INTO teams (name) VALUES ('Existing team') RETURNING id")
        job = fetch_one(
            """INSERT INTO jobs (slug, title, location, description, created_by)
            VALUES ('existing', 'Existing', 'Office', 'Description', %s) RETURNING id""", (user["id"],),
        )
        cursor.execute((schema_dir / "0002_departments_and_audit.sql").read_text(encoding="utf-8"))
        upgraded_team = fetch_one("SELECT department_id, is_active FROM teams WHERE id = %s", (team["id"],))
        upgraded_job = fetch_one("SELECT department_id FROM jobs WHERE id = %s", (job["id"],))
        assert upgraded_team["department_id"] == upgraded_job["department_id"]
        assert upgraded_team["is_active"] is True
        assert fetch_one("SELECT is_active FROM departments")["is_active"] is False
        cursor.execute((schema_dir / "0003_google_auth.sql").read_text(encoding="utf-8"))
        execute("INSERT INTO google_identities (user_id, subject, hosted_domain) VALUES (%s, 'test-subject', 'example.test')", (user["id"],))
        cursor.execute((schema_dir / "0003_google_auth_down.sql").read_text(encoding="utf-8"))
        assert fetch_one("SELECT id FROM users")["id"] == user["id"]
        cursor.execute((schema_dir / "0003_google_auth.sql").read_text(encoding="utf-8"))
        assert fetch_one("SELECT COUNT(*) AS total FROM google_identities")["total"] == 0
        cursor.execute((schema_dir / "0003_google_auth_down.sql").read_text(encoding="utf-8"))
        cursor.execute((schema_dir / "0002_departments_and_audit_down.sql").read_text(encoding="utf-8"))
        assert fetch_one("SELECT id FROM teams")["id"] == team["id"]
        assert fetch_one("SELECT id FROM jobs")["id"] == job["id"]
        cursor.execute((schema_dir / "0002_departments_and_audit.sql").read_text(encoding="utf-8"))
        assert fetch_one("SELECT COUNT(*) AS total FROM departments")["total"] == 1
        cursor.execute('SET LOCAL search_path TO public')
        # pytest rolls back this entire test, including the isolated schema.

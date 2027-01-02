"""Use a disposable committed schema so threads exercise real transaction isolation."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import psycopg
import pytest
from django.db import connection, connections
from ninja.errors import HttpError
from psycopg import sql

from apps.common import permissions as P
from apps.common.authentication import AuthenticatedUser
from apps.people.services.employees import patch_employee


@pytest.mark.django_db
def test_concurrent_reporting_changes_cannot_create_mutual_manager_loop():
    schema = "people_concurrency_" + uuid4().hex
    schema_dir = Path(__file__).resolve().parents[2] / "common" / "db" / "schema"
    with psycopg.connect(**connection.get_connection_params(), autocommit=True) as setup:
        with setup.cursor() as cursor:
            cursor.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
            try:
                cursor.execute(sql.SQL("SET search_path TO {}, public").format(sql.Identifier(schema)))
                for script in ("0001_initial.sql", "0002_departments_and_audit.sql", "0004_recruitment_intake.sql",
                               "0009_data_protection.sql", "0015_blood_group.sql"):
                    cursor.execute((schema_dir / script).read_text(encoding="utf-8"))
                # From 0021, which also needs tables that are not here.
                cursor.execute("ALTER TABLE employees ADD COLUMN wedding_date date, ADD COLUMN wedding_date_enc text")
                # From 0048.
                cursor.execute("ALTER TABLE employees ADD COLUMN leave_group text NOT NULL DEFAULT 'consultant'")
                # From 0051.
                cursor.execute("ALTER TABLE employees ADD COLUMN emergency_contact_relation text, ADD COLUMN emergency_contact_relation_enc text")
                operator, first, second = uuid4(), uuid4(), uuid4()
                for user_id, role in ((operator, "super_admin"), (first, "employee"), (second, "employee")):
                    cursor.execute("INSERT INTO users (id, email, name, role) VALUES (%s, %s, 'Test', %s)",
                                   (user_id, f"{user_id}@example.test", role))
                employee_ids = []
                for user_id in (first, second):
                    cursor.execute("""INSERT INTO employees (user_id, job_title, joined_on)
                        VALUES (%s, 'Engineer', '2020-01-01') RETURNING id""", (user_id,))
                    employee_ids.append(cursor.fetchone()[0])
                actor = AuthenticatedUser(operator, "operator@example.test", "Operator", "super_admin",
                                          frozenset(P.expand({"people.manage"})))
                barrier = Barrier(2)

                def change(employee_id, manager_id):
                    thread_connection = connections["default"]
                    thread_connection.close()
                    try:
                        with thread_connection.cursor() as thread_cursor:
                            thread_cursor.execute(sql.SQL("SET search_path TO {}, public").format(sql.Identifier(schema)))
                        barrier.wait(timeout=15)
                        try:
                            patch_employee(actor, employee_id, {"manager_id": manager_id})
                            return 200
                        except HttpError as exc:
                            return exc.status_code
                    finally:
                        thread_connection.close()

                with ThreadPoolExecutor(max_workers=2) as executor:
                    a = executor.submit(change, employee_ids[0], employee_ids[1])
                    b = executor.submit(change, employee_ids[1], employee_ids[0])
                    assert sorted((a.result(timeout=45), b.result(timeout=45))) == [200, 400]
                cursor.execute("SELECT id, manager_id FROM employees")
                managers = dict(cursor.fetchall())
                assert not (managers[employee_ids[0]] == employee_ids[1]
                            and managers[employee_ids[1]] == employee_ids[0])
            finally:
                cursor.execute("SET search_path TO public")
                cursor.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))

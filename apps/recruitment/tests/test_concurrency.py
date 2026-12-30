"""Real independent PostgreSQL transactions in a disposable committed schema."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import psycopg
import pytest
from django.db import connection, connections
from django.test import RequestFactory
from ninja.errors import HttpError
from psycopg import sql

from apps.recruitment.api.schemas import ApplicationInput
from apps.recruitment.services.intake import persist
from apps.recruitment.services.protection import rate_limit


@pytest.mark.django_db
def test_simultaneous_duplicate_intake_and_rate_limit(settings):
    schema = 'intake_concurrency_' + uuid4().hex
    schema_dir = Path(__file__).resolve().parents[2] / 'common' / 'db' / 'schema'
    payload = ApplicationInput(full_name='Synthetic', email='synthetic@example.test', phone='1234567890',
        city='Test', experience_years=0, notice_period_days=0, class_10='80%', class_12='80%',
        degree='B.Tech', consent=True, consent_version='test-v1', bot_token='test-token')
    with psycopg.connect(**connection.get_connection_params(), autocommit=True) as setup:
        with setup.cursor() as cursor:
            cursor.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
            try:
                cursor.execute(sql.SQL('SET search_path TO {}, public').format(sql.Identifier(schema)))
                for script in ('0001_initial.sql', '0002_departments_and_audit.sql', '0003_google_auth.sql', '0004_recruitment_intake.sql',
                               '0005_review_and_screening.sql', '0006_interviews.sql', '0009_data_protection.sql', '0027_ats_steps.sql',
                               '0028_interview_approval.sql', '0029_pay_split.sql', '0030_shortlisted_and_hr_scheduling.sql'):
                    cursor.execute((schema_dir / script).read_text(encoding='utf-8'))
                cursor.execute("INSERT INTO users (email,name,role) VALUES ('admin@example.test','Test','hr') RETURNING id")
                actor_id = cursor.fetchone()[0]
                cursor.execute("INSERT INTO departments (name) VALUES ('Engineering') RETURNING id")
                department_id = cursor.fetchone()[0]
                cursor.execute("""INSERT INTO jobs (slug,title,description,location,department_id,created_by,status)
                    VALUES ('test','Test','Build','Office',%s,%s,'open') RETURNING id""", (department_id, actor_id))
                job_id = cursor.fetchone()[0]
                cursor.execute("""INSERT INTO job_channels (job_id,platform,tracking_code,status,posted_by,posted_at)
                    VALUES (%s,'career_page','code','live',%s,now())""", (job_id, actor_id))

                def race(operation):
                    barrier = Barrier(2)
                    def run():
                        thread_db = connections['default']
                        thread_db.close()
                        try:
                            with thread_db.cursor() as thread_cursor:
                                thread_cursor.execute(sql.SQL('SET search_path TO {}, public').format(sql.Identifier(schema)))
                            barrier.wait(timeout=15)
                            try:
                                operation()
                                return 200
                            except HttpError as exc:
                                return exc.status_code
                        finally:
                            thread_db.close()
                    with ThreadPoolExecutor(max_workers=2) as executor:
                        first, second = executor.submit(run), executor.submit(run)
                        return sorted((first.result(timeout=45), second.result(timeout=45)))

                assert race(lambda: persist('test', payload, 'resume.pdf', 'application/pdf', b'synthetic-test-only')) == [200, 200]
                for table in ('candidates', 'applications', 'resumes', 'resume_contents', 'application_consents', 'stage_events'):
                    cursor.execute(sql.SQL('SELECT COUNT(*) FROM {}').format(sql.Identifier(table)))
                    assert cursor.fetchone()[0] == 1
                settings.RECRUITMENT_INTAKE_PER_MINUTE = 1
                assert race(lambda: rate_limit(RequestFactory().post('/'))) == [200, 429]
            finally:
                cursor.execute('SET search_path TO public')
                cursor.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))

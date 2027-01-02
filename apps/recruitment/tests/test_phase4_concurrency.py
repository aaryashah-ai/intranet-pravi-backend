from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import psycopg
import pytest
from django.db import connection, connections, transaction
from ninja.errors import HttpError
from psycopg import sql

from apps.common import permissions as P
from apps.common.authentication import AuthenticatedUser
from apps.common.db.locks import lock_people_graph
from apps.common.db.queries import execute
from apps.recruitment.api.workflow_schemas import CallInput, RejectionRequest, ReviewDecision
from apps.recruitment.services.screening import log_call
from apps.recruitment.services.templates import queue_rejection
from apps.recruitment.services.workflow import decide, remind_overdue


@pytest.mark.django_db
def test_concurrent_decisions_calls_rejections_and_reminders():
    schema = 'review_concurrency_' + uuid4().hex
    scripts = Path(__file__).resolve().parents[2] / 'common' / 'db' / 'schema'
    with psycopg.connect(**connection.get_connection_params(), autocommit=True) as setup:
        with setup.cursor() as cursor:
            cursor.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
            try:
                cursor.execute(sql.SQL('SET search_path TO {}, public').format(sql.Identifier(schema)))
                for script in ('0001_initial.sql','0002_departments_and_audit.sql','0003_google_auth.sql','0004_recruitment_intake.sql','0005_review_and_screening.sql','0006_interviews.sql','0009_data_protection.sql','0027_ats_steps.sql','0028_interview_approval.sql','0029_pay_split.sql','0030_shortlisted_and_hr_scheduling.sql','0034_automatic_emails.sql'):
                    cursor.execute((scripts / script).read_text(encoding='utf-8'))
                cursor.execute('ALTER TABLE users ADD COLUMN onboarding_id uuid, ADD COLUMN is_joining boolean NOT NULL DEFAULT false')  # Of 0038.
                cursor.execute("INSERT INTO users (email,name,role) VALUES ('reviewer@example.test','Synthetic HR','hr') RETURNING id")
                actor_id = cursor.fetchone()[0]
                powers = {'reviews.do','candidates.manage','calls.log','pay.view'}
                powers = P.split(powers)
                for key in powers:
                    cursor.execute('INSERT INTO permissions (key,name) VALUES (%s,%s) ON CONFLICT DO NOTHING', (key, key))
                cursor.execute("INSERT INTO user_permissions (user_id,permission_id,granted_by) SELECT %s,id,%s FROM permissions WHERE key=ANY(%s)", (actor_id,actor_id,list(powers)))
                cursor.execute("INSERT INTO employees (user_id,job_title,joined_on) VALUES (%s,'HR','2020-01-01') RETURNING id", (actor_id,))
                employee_id = cursor.fetchone()[0]
                cursor.execute("INSERT INTO departments (name) VALUES ('Engineering') RETURNING id")
                department_id = cursor.fetchone()[0]
                cursor.execute("INSERT INTO jobs (slug,title,description,location,department_id,created_by,status) VALUES ('test','Test','Build','Office',%s,%s,'open') RETURNING id", (department_id, actor_id))
                job_id = cursor.fetchone()[0]
                cursor.execute("INSERT INTO candidates (full_name,email,delete_after) VALUES ('Synthetic','synthetic@example.test','2029-01-01') RETURNING id")
                candidate_id = cursor.fetchone()[0]
                cursor.execute("INSERT INTO applications (candidate_id,job_id,channel,step) VALUES (%s,%s,'career_page','shortlist_pending') RETURNING id", (candidate_id,job_id))
                application_id = cursor.fetchone()[0]
                cursor.execute("INSERT INTO reviews (application_id,reviewer_id,assigned_by,due_at,batch_id) VALUES (%s,%s,%s,now()+interval '1 day',%s) RETURNING id", (application_id,employee_id,actor_id,uuid4()))
                review_id = cursor.fetchone()[0]
                actor = AuthenticatedUser(actor_id,'reviewer@example.test','Synthetic HR','hr',frozenset(powers))

                def race(first, second):
                    barrier = Barrier(2)
                    def run(operation):
                        db = connections['default']
                        db.close()
                        try:
                            with db.cursor() as worker:
                                worker.execute(sql.SQL('SET search_path TO {}, public').format(sql.Identifier(schema)))
                            barrier.wait(timeout=15)
                            try:
                                operation()
                                return 200
                            except HttpError as exc:
                                return exc.status_code
                        finally:
                            db.close()
                    with ThreadPoolExecutor(max_workers=2) as pool:
                        a,b = pool.submit(run,first),pool.submit(run,second)
                        return sorted((a.result(timeout=45),b.result(timeout=45)))

                assert race(lambda: decide(actor,review_id,ReviewDecision(request_id=uuid4(),decision='shortlist')),
                            lambda: decide(actor,review_id,ReviewDecision(request_id=uuid4(),decision='not_shortlist'))) == [200,409]
                cursor.execute('SELECT status FROM reviews WHERE id=%s',(review_id,))
                assert cursor.fetchone()[0] == 'done'
                cursor.execute("UPDATE applications SET step='screening_pending',left_step=NULL WHERE id=%s",(application_id,))
                payload = CallInput(request_id=uuid4(),outcome='no_answer')
                assert race(lambda: log_call(actor,application_id,payload),lambda: log_call(actor,application_id,payload)) == [200,200]
                cursor.execute('SELECT COUNT(*) FROM screening_calls')
                assert cursor.fetchone()[0] == 1
                cursor.execute("UPDATE applications SET step='rejected',left_step='screening_pending' WHERE id=%s",(application_id,))
                cursor.execute("INSERT INTO stage_events (application_id,from_stage,to_stage,changed_by) VALUES (%s,'shortlisted','rejected',%s)",(application_id,actor_id))
                cursor.execute("INSERT INTO email_templates (key,name,subject,body,updated_by) VALUES ('candidate_rejection','Test','Test {{job_title}}','Synthetic notice',%s) RETURNING id",(actor_id,))
                template_id = cursor.fetchone()[0]
                assert race(lambda: queue_rejection(actor,application_id,RejectionRequest(request_id=uuid4(),template_id=template_id)),
                            lambda: queue_rejection(actor,application_id,RejectionRequest(request_id=uuid4(),template_id=template_id))) == [200,200]
                cursor.execute("SELECT COUNT(*) FROM email_outbox WHERE dedupe_key LIKE 'rejection:%'")
                assert cursor.fetchone()[0] == 1
                cursor.execute("UPDATE applications SET step='shortlist_pending',left_step=NULL WHERE id=%s",(application_id,))
                cursor.execute("INSERT INTO reviews (application_id,reviewer_id,assigned_by,assigned_at,due_at,batch_id) VALUES (%s,%s,%s,now()-interval '2 days',now()-interval '1 day',%s)",(application_id,employee_id,actor_id,uuid4()))
                assert race(remind_overdue,remind_overdue) == [200,200]
                cursor.execute("SELECT COUNT(*) FROM email_outbox WHERE dedupe_key LIKE '%:late:%'")
                assert cursor.fetchone()[0] == 1
                cursor.execute("UPDATE applications SET step='screening_pending',left_step=NULL WHERE id=%s",(application_id,))
                cursor.execute("UPDATE reviews SET status='withdrawn' WHERE status='pending'")
                second_call = CallInput(request_id=uuid4(),outcome='no_answer')
                def demote():
                    with transaction.atomic():
                        lock_people_graph()
                        execute("UPDATE users SET role='admin' WHERE id=%s",(actor_id,))
                result = race(demote,lambda: log_call(actor,application_id,second_call))
                assert result in ([200,200],[200,403])
                # Even replaying an already successful request cannot use a stale HR role.
                assert race(lambda: log_call(actor,application_id,second_call),lambda: log_call(actor,application_id,second_call)) == [403,403]
            finally:
                cursor.execute('SET search_path TO public')
                cursor.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))

"""Real PostgreSQL races in an isolated schema, with one connection per worker."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from threading import Barrier
from uuid import uuid4
import psycopg
from psycopg import sql
import pytest
from django.db import connection, connections
from django.utils import timezone
from ninja.errors import HttpError
from apps.common import permissions as P
from apps.common.authentication import AuthenticatedUser
from apps.recruitment.api.interview_schemas import Confirmation, Schedule, Submission, Reschedule
from apps.recruitment.services import interviews as service


@pytest.mark.django_db
def test_concurrent_bookings_feedback_and_rescheduling():
    schema='interview_race_'+uuid4().hex
    scripts=Path(__file__).resolve().parents[2]/'common'/'db'/'schema'
    with psycopg.connect(**connection.get_connection_params(),autocommit=True) as setup:
        with setup.cursor() as cursor:
            cursor.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
            try:
                cursor.execute(sql.SQL('SET search_path TO {},public').format(sql.Identifier(schema)))
                for name in ('0001_initial','0002_departments_and_audit','0003_google_auth','0004_recruitment_intake','0005_review_and_screening','0006_interviews','0008_interview_sync','0009_data_protection','0027_ats_steps','0028_interview_approval','0029_pay_split','0030_shortlisted_and_hr_scheduling','0034_automatic_emails'):
                    cursor.execute((scripts/(name+'.sql')).read_text(encoding='utf-8'))
                cursor.execute('ALTER TABLE users ADD COLUMN onboarding_id uuid, ADD COLUMN is_joining boolean NOT NULL DEFAULT false')  # Of 0038.
                cursor.execute("INSERT INTO users(email,name,role) VALUES ('interviewer@example.test','Synthetic','hr') RETURNING id")
                user_id=cursor.fetchone()[0]
                powers={'interviews.take','interviews.schedule'}
                powers=P.split(powers)
                for key in powers:
                    cursor.execute('INSERT INTO permissions(key,name) VALUES (%s,%s) ON CONFLICT DO NOTHING',(key,key))
                cursor.execute('INSERT INTO user_permissions(user_id,permission_id,granted_by) SELECT %s,id,%s FROM permissions WHERE key=ANY(%s)',(user_id,user_id,list(powers)))
                cursor.execute("INSERT INTO employees(user_id,job_title,joined_on) VALUES (%s,'HR','2020-01-01') RETURNING id",(user_id,))
                employee_id=cursor.fetchone()[0]
                cursor.execute("INSERT INTO departments(name) VALUES ('Engineering') RETURNING id")
                department_id=cursor.fetchone()[0]
                cursor.execute("INSERT INTO jobs(slug,title,description,location,department_id,created_by,status) VALUES ('test','Test','Build','Office',%s,%s,'open') RETURNING id",(department_id,user_id))
                job_id=cursor.fetchone()[0]
                cursor.execute("INSERT INTO candidates(full_name,email,delete_after) VALUES ('Synthetic','candidate@example.test','2029-01-01') RETURNING id")
                candidate_id=cursor.fetchone()[0]
                cursor.execute("INSERT INTO applications(candidate_id,job_id,channel,step,round) VALUES (%s,%s,'career_page','schedule_pending',1) RETURNING id",(candidate_id,job_id))
                application_id=cursor.fetchone()[0]
                cursor.execute("INSERT INTO interview_rounds(position,name) VALUES (1,'Technical')")
                actor=AuthenticatedUser(user_id,'interviewer@example.test','Synthetic','hr',frozenset(powers))

                def race(first,second):
                    barrier=Barrier(2)
                    def run(operation):
                        db=connections['default']
                        db.close()
                        try:
                            with db.cursor() as worker:
                                worker.execute(sql.SQL('SET search_path TO {},public').format(sql.Identifier(schema)))
                            barrier.wait(timeout=15)
                            try:
                                operation()
                                return 200
                            except HttpError as exc:
                                return exc.status_code
                        finally:
                            db.close()
                    with ThreadPoolExecutor(max_workers=2) as pool:
                        a,b=pool.submit(run,first),pool.submit(run,second)
                        return sorted((a.result(timeout=60),b.result(timeout=60)))

                start=timezone.now()+timedelta(days=2)
                def booking():
                    return Schedule(request_id=uuid4(),round=1,panel_ids=[employee_id],starts_at=start,ends_at=start+timedelta(hours=1))
                assert race(lambda:service.schedule(actor,application_id,booking()),lambda:service.schedule(actor,application_id,booking()))==[200,409]
                cursor.execute('SELECT id FROM interviews')
                interview_id=cursor.fetchone()[0]
                def move():
                    return Reschedule(request_id=uuid4(),starts_at=start+timedelta(hours=2),ends_at=start+timedelta(hours=3),reason='Candidate request',expected_revision=1)
                assert race(lambda:service.update_time(actor,interview_id,move()),lambda:service.update_time(actor,interview_id,move()))==[200,409]
                cursor.execute('SELECT revision FROM interviews')
                assert cursor.fetchone()[0]==2
                cursor.execute("UPDATE interviews SET starts_at=now()-interval '2 hours',ends_at=now()-interval '1 hour'")
                def confirmation():
                    return Confirmation(request_id=uuid4(),took_place=True)
                assert race(lambda:service.confirm(actor,interview_id,confirmation()),lambda:service.confirm(actor,interview_id,confirmation()))==[200,409]
                def feedback():
                    return Submission(request_id=uuid4(),answers=[],note='Synthetic confidential feedback',result='cleared')
                assert race(lambda:service.submit(actor,interview_id,feedback()),lambda:service.submit(actor,interview_id,feedback()))==[200,409]
                cursor.execute('SELECT COUNT(*) FROM feedback')
                assert cursor.fetchone()[0]==1
            finally:
                cursor.execute('SET search_path TO public')
                cursor.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))

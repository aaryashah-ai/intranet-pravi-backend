"""Existing candidates and jobs must land on the right step, and the change must be reversible."""
import importlib
from pathlib import Path
from uuid import uuid4

import pytest
from django.db import connection
from psycopg.types.json import Jsonb

from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.tests.test_authentication import create_user

pytestmark = pytest.mark.django_db
SCRIPTS = Path(__file__).resolve().parents[2] / 'common' / 'db' / 'schema'
OLD = ('0001_initial', '0002_departments_and_audit', '0003_google_auth', '0004_recruitment_intake', '0005_review_and_screening',
       '0006_interviews', '0008_interview_sync', '0009_data_protection')


@pytest.fixture
def old_database():
    """The tables as they were before the steps, in a schema of their own."""
    name = 'steps_migration_' + uuid4().hex
    with connection.cursor() as cursor:
        cursor.execute(f'CREATE SCHEMA "{name}"')
        cursor.execute(f'SET LOCAL search_path TO "{name}", public')
        for script in OLD:
            cursor.execute((SCRIPTS / f'{script}.sql').read_text(encoding='utf-8'))
        yield lambda script: cursor.execute((SCRIPTS / f'{script}.sql').read_text(encoding='utf-8'))
        cursor.execute('SET LOCAL search_path TO public')


def make(role='hr'):
    user = fetch_one("INSERT INTO users (email,name,role) VALUES (%s,'Test',%s) RETURNING id", (f'{uuid4()}@example.test', role))['id']
    employee = fetch_one("INSERT INTO employees (user_id,job_title,joined_on) VALUES (%s,'HR','2020-01-01') RETURNING id", (user,))['id']
    return user, employee


def test_old_candidates_land_on_the_right_step_and_back(old_database):
    hr, employee = make()
    admin, _ = make('admin')
    department = fetch_one("INSERT INTO departments (name) VALUES ('Engineering') RETURNING id")['id']
    jobs = [fetch_one("""INSERT INTO jobs (slug,title,description,location,department_id,created_by,status)
        VALUES (%s,'Test','Build','Office',%s,%s,'open') RETURNING id""", (slug, department, creator))['id']
        for slug, creator in (('by-hr', hr), ('by-admin', admin))]

    def candidate(label, stage, came_from=None, interviews=()):
        """interviews: (round, hours until the end, outcome)"""
        person = fetch_one("INSERT INTO candidates (full_name,email,delete_after) VALUES (%s,%s,'2030-01-01') RETURNING id",
                           (label, f'{uuid4()}@example.test'))['id']
        application = fetch_one("INSERT INTO applications (candidate_id,job_id,channel,stage) VALUES (%s,%s,'career_page',%s) RETURNING id",
                                (person, jobs[0], stage))['id']
        execute("INSERT INTO stage_events (application_id,to_stage,changed_at) VALUES (%s,'applied',now()-interval '9 days')", (application,))
        if came_from:
            execute("INSERT INTO stage_events (application_id,from_stage,to_stage,changed_by,changed_at) VALUES (%s,%s,%s,%s,now()-interval '2 days')",
                    (application, came_from, stage, hr))
        for round, hours, outcome in interviews:
            interview = fetch_one("""INSERT INTO interviews (application_id,round,round_name,starts_at,ends_at,provider,scheduled_by)
                VALUES (%s,%s,'Round',now()+(%s-1)*interval '1 hour',now()+%s*interval '1 hour','in_person',%s) RETURNING id""",
                (application, round, hours, hours, hr))['id']
            execute('INSERT INTO interview_panel (interview_id,interviewer_id) VALUES (%s,%s)', (interview, employee))
            if outcome == 'feedback':
                execute("""INSERT INTO feedback (interview_id,submitted_by,answers,note,result) VALUES (%s,%s,%s,'Fine','cleared')""",
                        (interview, employee, Jsonb([])))
            elif outcome == 'excused':
                execute("""INSERT INTO feedback_skips (interview_id,asked_by,reason,status,decided_by,decided_at)
                    VALUES (%s,%s,'Away','excused',%s,now())""", (interview, hr, admin))
            elif outcome == 'cancelled':
                execute("UPDATE interviews SET status='cancelled' WHERE id=%s", (interview,))

    past, future = -5, 48
    cases = [  # label, old stage, stage before, interviews, new step, round, step to return to, stage after going back
        ('new', 'applied', None, (), 'applied', None, None, 'applied'),
        ('review', 'in_review', 'applied', (), 'shortlist_pending', None, None, 'in_review'),
        ('to call', 'shortlisted', 'in_review', (), 'screening_pending', None, None, 'shortlisted'),
        ('to book', 'screened', 'shortlisted', (), 'schedule_pending', 1, None, 'screened'),
        ('no booking', 'interviewing', 'shortlisted', (), 'schedule_pending', 1, None, 'screened'),
        ('cancelled', 'interviewing', 'screened', [(1, future, 'cancelled')], 'schedule_pending', 1, None, 'screened'),
        ('booked', 'interviewing', 'screened', [(1, future, None)], 'scheduled', 1, None, 'interviewing'),
        ('ended', 'interviewing', 'screened', [(1, past, None)], 'scheduled', 1, None, 'interviewing'),
        ('reported', 'interviewing', 'screened', [(1, past, 'feedback')], 'feedback_submitted', 1, None, 'interviewing'),
        ('excused', 'interviewing', 'screened', [(1, past, 'excused')], 'feedback_submitted', 1, None, 'interviewing'),
        ('excused early', 'interviewing', 'screened', [(1, future, 'excused')], 'scheduled', 1, None, 'interviewing'),
        ('second', 'interviewing', 'screened', [(1, past * 20, 'feedback'), (2, future, None)], 'scheduled', 2, None, 'interviewing'),
        ('offered', 'offer', 'interviewing', [(1, past, 'feedback')], 'call_pending', 1, None, 'offer'),
        ('hired', 'hired', 'offer', [(1, past, 'feedback')], 'accepted', 1, None, 'hired'),
        ('imported', 'on_hold', None, (), 'applied', None, None, 'applied'),
        ('paused review', 'on_hold', 'in_review', (), 'applied', None, None, 'applied'),
        ('paused call', 'on_hold', 'shortlisted', (), 'screening_pending', None, None, 'shortlisted'),
        ('paused booking', 'on_hold', 'screened', (), 'schedule_pending', 1, None, 'screened'),
        ('paused interview', 'on_hold', 'interviewing', [(1, past, 'feedback')], 'on_hold', 1, None, 'on_hold'),
        ('rejected early', 'rejected', 'in_review', (), 'rejected', None, 'shortlist_pending', 'rejected'),
        ('rejected late', 'rejected', 'interviewing', [(1, past, 'feedback')], 'rejected', 1, 'feedback_submitted', 'rejected'),
        ('rejected odd', 'rejected', None, (), 'rejected', None, 'applied', 'rejected'),
        ('withdrew', 'withdrawn', 'shortlisted', (), 'withdrawn', None, 'screening_pending', 'withdrawn'),
        ('refused offer', 'withdrawn', 'offer', [(1, past, 'feedback')], 'offer_rejected', 1, None, 'withdrawn'),
    ]
    for label, stage, came_from, interviews, *_ in cases:
        candidate(label, stage, came_from, interviews)

    old_database('0027_ats_steps')
    rows = {row['full_name']: row for row in fetch_all('SELECT c.full_name,a.* FROM applications a JOIN candidates c ON c.id=a.candidate_id')}
    for label, _, came_from, _, step, round, left, _ in cases:
        row = rows[label]
        assert (row['step'], row['round'], row['left_step']) == (step, round, left), label
        assert (row['joined_at'] is not None) == (label == 'hired'), label
    assert (rows['review']['step_since'] - rows['new']['step_since']).days == 7
    assert fetch_one('SELECT COUNT(*) AS n FROM interviews WHERE took_place')['n'] == fetch_one('SELECT COUNT(*) AS n FROM feedback')['n']
    owners = {row['slug']: (row['hr_owner_id'], row['version_no'], row['version_of']) for row in fetch_all('SELECT * FROM jobs')}
    assert owners == {'by-hr': (hr, 1, None), 'by-admin': (None, 1, None)}

    old_database('0027_ats_steps_down')
    rows = {row['full_name']: row['stage'] for row in fetch_all('SELECT c.full_name,a.stage FROM applications a JOIN candidates c ON c.id=a.candidate_id')}
    assert rows == {label: back for label, *_, back in cases}
    old_database('0027_ats_steps')  # And it can be applied again.


def test_only_super_admins_keep_interview_scheduling():
    people = {role: create_user(role=role, permissions={'interviews.schedule', 'candidates.manage'}) for role in ('hr', 'admin', 'super_admin')}
    importlib.import_module('apps.common.db.migrations.0027_ats_steps').keep_scheduling_with_super_admins(None, None)
    left = fetch_all("""SELECT up.user_id FROM user_permissions up JOIN permissions p ON p.id=up.permission_id WHERE p.key='interviews.schedule'""")
    assert [row['user_id'] for row in left] == [people['super_admin']]
    assert fetch_one("SELECT COUNT(*) AS n FROM audit_events WHERE action='permission.revoked'")['n'] == 2
    assert fetch_one("""SELECT COUNT(*) AS n FROM user_permissions up JOIN permissions p ON p.id=up.permission_id
        WHERE p.key='candidates.manage'""")['n'] == 3


def test_shortlisted_people_go_on_to_screening(old_database):
    for script in ('0027_ats_steps', '0028_interview_approval', '0029_pay_split'):
        old_database(script)
    hr, _ = make()
    department = fetch_one("INSERT INTO departments (name) VALUES ('Engineering') RETURNING id")['id']
    jobs = {status: fetch_one("""INSERT INTO jobs (slug,title,description,location,department_id,created_by,status)
        VALUES (%s,'Test','Build','Office',%s,%s,%s) RETURNING id""", (status, department, hr, status))['id'] for status in ('draft', 'open')}
    people = {}
    for label, step, left in (('yes', 'shortlisted', None), ('left', 'withdrawn', 'shortlisted'), ('new', 'applied', None)):
        person = fetch_one("INSERT INTO candidates (full_name,email,delete_after) VALUES (%s,%s,'2030-01-01') RETURNING id",
                           (label, f'{uuid4()}@example.test'))['id']
        people[label] = fetch_one("""INSERT INTO applications (candidate_id,job_id,channel,step,left_step,step_since)
            VALUES (%s,%s,'career_page',%s,%s,now()-interval '3 days') RETURNING id,step_since""", (person, jobs['open'], step, left))
        execute('INSERT INTO stage_events (application_id,to_stage,changed_by) VALUES (%s,%s,%s)', (people[label]['id'], step, hr))
    old_database('0030_shortlisted_and_hr_scheduling')
    rows = {row['id']: row for row in fetch_all('SELECT id,step,left_step,step_since FROM applications')}
    assert [(rows[p['id']]['step'], rows[p['id']]['left_step']) for p in people.values()] == [
        ('screening_pending', None), ('withdrawn', 'screening_pending'), ('applied', None)]
    assert rows[people['yes']['id']]['step_since'] == people['yes']['step_since']  # They have been waiting since then.
    assert fetch_all('SELECT application_id,from_stage,changed_by FROM stage_events WHERE to_stage=%s', ('screening_pending',)) == [
        {'application_id': people['yes']['id'], 'from_stage': 'shortlisted', 'changed_by': hr}]
    assert {row['status']: row['opened_at'] is not None for row in fetch_all('SELECT status,opened_at FROM jobs')} == {'draft': False, 'open': True}
    old_database('0030_shortlisted_and_hr_scheduling_down')
    old_database('0030_shortlisted_and_hr_scheduling')  # And it can be applied again.


def test_existing_hr_accounts_can_schedule():
    people = {role: create_user(role=role, permissions={'candidates.manage'}) for role in ('hr', 'admin')}
    give = importlib.import_module('apps.common.db.migrations.0030_shortlisted_and_hr_scheduling').let_hr_schedule
    give(None, None)
    give(None, None)
    holders = fetch_all("""SELECT up.user_id FROM user_permissions up JOIN permissions p ON p.id=up.permission_id WHERE p.key='interviews.schedule'""")
    assert [row['user_id'] for row in holders] == [people['hr']]
    assert fetch_one("SELECT COUNT(*) AS n FROM audit_events WHERE action='permission.granted'")['n'] == 1
    assert [row['key'] for row in fetch_all("SELECT key FROM permissions WHERE key='interviews.schedule' AND default_roles ?& ARRAY['hr','super_admin']")]

import io
from pathlib import Path
from uuid import uuid4
import pytest
from django.core.management import call_command, CommandError
from django.db import connection, DatabaseError, transaction
from apps.common.db.queries import execute, fetch_one
from .test_reviews import post, patch, reviewers

pytestmark = pytest.mark.django_db


def test_phase4_migration_reverse_and_reapply():
    schema = 'phase4_migration_' + uuid4().hex
    scripts = Path(__file__).resolve().parents[2] / 'common' / 'db' / 'schema'
    with connection.cursor() as cursor:
        cursor.execute(f'CREATE SCHEMA "{schema}"')
        cursor.execute(f'SET LOCAL search_path TO "{schema}", public')
        for script in ('0001_initial.sql','0002_departments_and_audit.sql','0003_google_auth.sql','0004_recruitment_intake.sql','0005_review_and_screening.sql'):
            cursor.execute((scripts / script).read_text(encoding='utf-8'))
        cursor.execute((scripts / '0005_review_and_screening_down.sql').read_text(encoding='utf-8'))
        cursor.execute((scripts / '0005_review_and_screening.sql').read_text(encoding='utf-8'))
        assert fetch_one('SELECT COUNT(*) AS n FROM recruitment_commands')['n'] == 0
        cursor.execute('SET LOCAL search_path TO public')


def test_phase4_rollback_guard_preserves_automatic_history(reviewers, submit):
    submit()
    script = Path(__file__).resolve().parents[2] / 'common' / 'db' / 'schema' / '0005_review_and_screening_down.sql'
    with pytest.raises(DatabaseError, match='Automatic assignments'), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(script.read_text(encoding='utf-8'))
    assert fetch_one('SELECT COUNT(*) AS n FROM reviews')['n'] == 1


def test_failed_review_decision_rolls_back_everything(reviewers, submit, monkeypatch):
    _, application = submit()
    review_id = fetch_one('SELECT id FROM reviews')['id']
    def fail(*args, **kwargs):
        raise RuntimeError('Synthetic audit failure')
    monkeypatch.setattr('apps.recruitment.services.workflow.audit',fail)
    with pytest.raises(RuntimeError):
        post(reviewers[0][1],f'reviews/{review_id}/decision/',{'decision':'shortlist'})
    assert fetch_one('SELECT status FROM reviews')['status'] == 'pending'
    assert fetch_one('SELECT stage FROM applications')['stage'] == 'in_review'
    assert fetch_one('SELECT COUNT(*) AS n FROM recruitment_commands')['n'] == 0


def test_assignment_idempotency_key_collision_and_missing_configuration(admin, submit, reviewers):
    job, application = submit()
    payload = {'request_id':str(uuid4()),'job_id':job['id'],'main_application_ids':[str(application['id'])]}
    assert post(admin[1],'reviews/assign/',payload).status_code == 200
    assert post(admin[1],'reviews/assign/',{**payload,'main_application_ids':[],'helper_application_ids':[str(application['id'])]}).status_code == 409
    patch(admin[1],'settings/recruitment/',{'main_reviewer_id':None,'helper_reviewer_id':None})
    assert post(admin[1],'reviews/assign/',{**payload,'request_id':str(uuid4())}).status_code == 400


def test_reminder_command_rejects_invalid_batch_size():
    with pytest.raises(CommandError):
        call_command('remind_overdue_reviews',limit=0,stdout=io.StringIO())

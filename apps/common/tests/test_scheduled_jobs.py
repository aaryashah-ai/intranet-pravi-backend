from datetime import datetime, timedelta

import pytest
from django.core.management import CommandError, call_command

from apps.common.db.queries import execute
from deployment.server import jobs as scheduled
from deployment.server.jobs import IST, due_jobs, jobs_between


def leave_jobs(*moment):
    return [job for job in due_jobs(datetime(*moment, tzinfo=IST)) if 'leave' in job[0] and 'pending' not in job[0]]


def test_quarterly_leave_runs_on_the_first_day_of_each_quarter():
    assert leave_jobs(2027, 4, 1, 0, 5) == [['credit_quarterly_leave', '--period', '2027-Q2']]
    assert leave_jobs(2027, 7, 1, 0, 5) == [['credit_quarterly_leave', '--period', '2027-Q3']]
    assert leave_jobs(2027, 10, 1, 0, 5) == [['credit_quarterly_leave', '--period', '2027-Q4']]
    assert leave_jobs(2027, 5, 1, 0, 5) == []
    assert leave_jobs(2027, 4, 2, 0, 5) == []


def test_new_year_closes_the_old_year_and_credits_the_first_quarter():
    assert leave_jobs(2027, 1, 1, 0, 5) == [['process_leave_year_end', '--year', '2026', '--with-q1']]


def test_leave_escalation_runs_on_weekdays_only():
    assert ['escalate_pending_leave'] in due_jobs(datetime(2027, 1, 4, 10, 30, tzinfo=IST))
    assert ['escalate_pending_leave'] not in due_jobs(datetime(2027, 1, 3, 10, 30, tzinfo=IST))


def test_retention_reminder_runs_on_the_first_of_the_month():
    assert ['remind_retention_review'] in due_jobs(datetime(2027, 2, 1, 9, 15, tzinfo=IST))
    assert ['remind_retention_review'] not in due_jobs(datetime(2027, 2, 2, 9, 15, tzinfo=IST))


def test_a_slow_job_does_not_hide_the_next_ones():
    last = datetime(2027, 4, 1, 0, 3, tzinfo=IST)
    jobs = jobs_between(last, last + timedelta(minutes=5))
    assert ['credit_quarterly_leave', '--period', '2027-Q2'] in jobs
    assert jobs.count(['sync_interviews']) == 1
    assert jobs_between(last, last) == []


@pytest.mark.django_db
def test_audit_check_notices_that_the_newest_event_was_deleted(tmp_path, monkeypatch):
    from uuid import uuid4

    from apps.common.services.audit import record_event

    monkeypatch.setattr(scheduled, 'AUDIT_HEAD', tmp_path / 'audit-head')
    scheduled.verify_audit_chain(call_command)
    assert not scheduled.AUDIT_HEAD.exists()
    for _ in range(2):
        record_event(actor_id=None, action='test', entity='test', entity_id=uuid4(), old_value={}, new_value={})
    scheduled.verify_audit_chain(call_command)
    assert scheduled.AUDIT_HEAD.read_text().startswith('2:')
    execute('ALTER TABLE audit_events DISABLE TRIGGER USER')
    execute('DELETE FROM audit_events WHERE chain_seq = 2')
    with pytest.raises(CommandError):
        scheduled.verify_audit_chain(call_command)

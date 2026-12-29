from datetime import datetime, timedelta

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


def test_a_slow_job_does_not_hide_the_next_ones():
    last = datetime(2027, 4, 1, 0, 3, tzinfo=IST)
    jobs = jobs_between(last, last + timedelta(minutes=5))
    assert ['credit_quarterly_leave', '--period', '2027-Q2'] in jobs
    assert jobs.count(['sync_interviews']) == 1
    assert jobs_between(last, last) == []

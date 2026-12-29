"""Runs the scheduled jobs on the server, one after another. All of them are safe to repeat."""
import logging
import time
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
MINUTE = timedelta(minutes=1)
logger = logging.getLogger('jobs')


def due_jobs(now):
    """Return the commands to run at this minute, in India time."""
    jobs = [['sync_interviews'], ['remind_overdue_reviews'], ['remind_missing_feedback']]
    if now.minute % 30 == 0 and now.weekday() < 5:
        jobs.append(['escalate_pending_leave'])
    if now.minute == 10:
        jobs.append(['prune_recruitment_intake'])
    if (now.hour, now.minute) == (3, 0):
        jobs.append(['clearsessions'])
    # Repeated every hour of the day, so a failure or restart at midnight does not skip a quarter.
    if now.day == 1 and now.minute == 5:
        if now.month == 1:
            jobs.append(['process_leave_year_end', '--year', str(now.year - 1), '--with-q1'])
        elif now.month in (4, 7, 10):
            jobs.append(['credit_quarterly_leave', '--period', f'{now.year}-Q{now.month // 3 + 1}'])
    return jobs


def jobs_between(last, now):
    """Return the jobs due after `last` up to `now`, each once, so a slow job never hides another."""
    jobs = []
    while last < now:
        last += MINUTE
        jobs += [job for job in due_jobs(last) if job not in jobs]
    return jobs


def run(job):
    from django.core.management import call_command
    from django.db import close_old_connections

    close_old_connections()
    try:
        call_command(*job)
    except Exception:
        logger.exception('Job failed: %s', ' '.join(job))


def main():
    import django
    django.setup()
    from apps.recruitment.integrations import google_calendar

    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    calendar_ready = google_calendar.configured()
    if not calendar_ready:
        logger.warning('GOOGLE_CALENDAR_* is not set, so interviews are not added to calendars')
    last = datetime.now(IST).replace(second=0, microsecond=0) - MINUTE
    while True:
        now = datetime.now(IST).replace(second=0, microsecond=0)
        for job in jobs_between(last, now):
            if job != ['sync_interviews'] or calendar_ready:
                run(job)
        last = now
        time.sleep(max(1, 60 - datetime.now(IST).second))


if __name__ == '__main__':
    main()

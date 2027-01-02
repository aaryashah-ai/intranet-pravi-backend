"""Runs the scheduled jobs on the server, one after another. All of them are safe to repeat."""
import io
import logging
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30))
MINUTE = timedelta(minutes=1)
# Newest verified audit event, kept outside the database so that deleting it there is noticed.
AUDIT_HEAD = Path('/state/audit-head')
logger = logging.getLogger('jobs')


def due_jobs(now):
    """Return the commands to run at this minute, in India time."""
    jobs = [['sync_interviews'], ['remind_overdue_reviews'], ['remind_missing_feedback'], ['create_accounts'], ['send_messages']]
    if now.minute % 30 == 0 and now.weekday() < 5:
        jobs.append(['escalate_pending_leave'])
    if now.minute == 10:
        jobs.append(['prune_recruitment_intake'])
    if (now.hour, now.minute) == (3, 0):
        jobs += [['clearsessions'], ['prune_assistant'], ['redact_outbox'], ['anonymize_candidates'], ['clean_onboarding'], ['verify_audit_chain']]
    # Repeated every hour of the day, so a failure or restart at midnight does not skip it.
    if (now.month, now.day, now.minute) == (1, 1, 5):
        jobs.append(['process_leave_year_end', '--year', str(now.year - 1), '--with-q1'])
    # Every day, because the leave policy decides on which day leave is given. A missed day is made up for the next day.
    if (now.hour, now.minute) in ((0, 6), (9, 6)):
        jobs.append(['credit_leave'])
    if (now.hour, now.minute) in ((0, 20), (9, 20)):  # The second run makes up for a failure or restart at night.
        jobs.append(['credit_special_days'])
    if (now.hour, now.minute) == (9, 30):
        jobs.append(['remind_onboarding'])
    if now.day == 1 and now.minute == 15 and now.hour >= 9:
        jobs.append(['remind_retention_review'])  # Sends once a month, however often it runs.
    return jobs


def jobs_between(last, now):
    """Return the jobs due after `last` up to `now`, each once, so a slow job never hides another."""
    jobs = []
    while last < now:
        last += MINUTE
        jobs += [job for job in due_jobs(last) if job not in jobs]
    return jobs


def verify_audit_chain(call_command):
    saved = AUDIT_HEAD.read_text().strip() if AUDIT_HEAD.exists() else ''
    output = io.StringIO()
    call_command('verify_audit_chain', *(['--expect', saved] if saved else []), stdout=output)
    head = output.getvalue().split()[-1]
    if not head.startswith('0:'):
        AUDIT_HEAD.write_text(head)
    logger.info('Audit events verified up to %s', head)


def run(job):
    from django.core.management import call_command
    from django.db import close_old_connections

    close_old_connections()
    try:
        if job == ['verify_audit_chain']:
            verify_audit_chain(call_command)
        else:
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

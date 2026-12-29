"""Delivery state for calendar and meeting provisioning."""
from apps.common.db.queries import execute, fetch_one
from apps.common.security.fields import CANDIDATES


def claim():
    """Lease the next due interview. Candidates off the interviewing stage are never newly invited."""
    return fetch_one("""UPDATE interviews SET sync_attempts=sync_attempts+1,
        sync_lease_until=clock_timestamp()+interval '5 minutes' WHERE id=(
        SELECT i.id FROM interviews i JOIN applications a ON a.id=i.application_id
        WHERE i.integration_status='pending' AND i.next_sync_at<=clock_timestamp()
        AND (i.sync_lease_until IS NULL OR i.sync_lease_until<=clock_timestamp())
        AND (i.status='cancelled' OR (i.ends_at>clock_timestamp() AND a.stage='interviewing'))
        ORDER BY i.starts_at,i.id LIMIT 1 FOR UPDATE OF i SKIP LOCKED) RETURNING *""")


def invitation(application_id):
    return CANDIDATES.open(fetch_one("""SELECT c.id,c.email,c.phone,c.email_enc,c.phone_enc,c.email_hmac,j.title AS job_title FROM applications a
        JOIN candidates c ON c.id=a.candidate_id JOIN jobs j ON j.id=a.job_id WHERE a.id=%s""", (application_id,)))


def save_zoom(interview_id, meeting_id, link):
    execute('UPDATE interviews SET zoom_meeting_id=%s,meeting_link=%s WHERE id=%s', (meeting_id, link, interview_id))


def save_event(interview_id, event_id, meet_link):
    execute('UPDATE interviews SET calendar_event_id=%s,meeting_link=COALESCE(%s,meeting_link) WHERE id=%s',
            (event_id, meet_link, interview_id))


def complete(interview):
    # A newer revision, or a lease taken over by another worker, keeps the interview pending.
    return fetch_one("""UPDATE interviews SET integration_status='synced',sync_error=NULL,sync_attempts=0,
        meeting_link=CASE WHEN status='cancelled' THEN NULL ELSE meeting_link END
        WHERE id=%s AND revision=%s AND sync_lease_until=%s RETURNING id""",
        (interview['id'], interview['revision'], interview['sync_lease_until']))


def fail(interview, code, final, delay_minutes):
    return fetch_one("""UPDATE interviews SET integration_status=CASE WHEN %s THEN 'failed' ELSE 'pending' END,
        sync_error=%s,next_sync_at=clock_timestamp()+(%s * interval '1 minute')
        WHERE id=%s AND revision=%s AND sync_lease_until=%s RETURNING id""",
        (final, code, delay_minutes, interview['id'], interview['revision'], interview['sync_lease_until']))


def release(interview):
    execute('UPDATE interviews SET sync_lease_until=NULL WHERE id=%s AND sync_lease_until=%s',
            (interview['id'], interview['sync_lease_until']))


def retry(interview_id):
    execute("""UPDATE interviews SET integration_status='pending',sync_attempts=0,sync_error=NULL,next_sync_at=now()
        WHERE id=%s""", (interview_id,))


def zoom_overlaps(starts_at, ends_at, exclude=None):
    return fetch_one("""SELECT COUNT(*) AS n FROM interviews WHERE provider='zoom' AND status='scheduled'
        AND starts_at<%s AND ends_at>%s AND (%s::uuid IS NULL OR id<>%s)""", (ends_at, starts_at, exclude, exclude))['n']

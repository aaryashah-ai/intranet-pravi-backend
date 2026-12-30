"""Edited automatic emails, and what was sent about an interview."""
from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.security.fields import CANDIDATES

PREFIX = 'auto_'


def saved():
    return {row['key'][len(PREFIX):]: row for row in fetch_all(r"SELECT * FROM email_templates WHERE key LIKE 'auto\_%%'", ())}


def get(key):
    return fetch_one('SELECT * FROM email_templates WHERE key=%s', (PREFIX + key,))


def save(key, *, name, subject, html, is_active, actor_id):
    return fetch_one("""INSERT INTO email_templates (key,name,subject,body,html,is_active,updated_by) VALUES (%s,%s,%s,'',%s,%s,%s)
        ON CONFLICT (key) DO UPDATE SET subject=EXCLUDED.subject,html=EXCLUDED.html,is_active=EXCLUDED.is_active,
            updated_by=EXCLUDED.updated_by,updated_at=now() RETURNING *""", (PREFIX + key, name, subject, html, is_active, actor_id))


def booking(interview_id):
    """What the emails about an interview say, except who reads them."""
    return CANDIDATES.open(fetch_one("""SELECT c.id,c.full_name,c.email,c.phone,c.email_enc,c.phone_enc,c.email_hmac,j.title AS job_title
        FROM interviews i JOIN applications a ON a.id=i.application_id JOIN candidates c ON c.id=a.candidate_id JOIN jobs j ON j.id=a.job_id
        WHERE i.id=%s""", (interview_id,)))


def hr(interview_id):
    """Whoever scheduled it first, then the HR owner of the job."""
    return fetch_all("""SELECT u.id AS user_id,u.email,u.name FROM interviews i JOIN applications a ON a.id=i.application_id
        JOIN jobs j ON j.id=a.job_id JOIN users u ON u.id=i.scheduled_by OR (u.id=j.hr_owner_id AND EXISTS (
            SELECT 1 FROM user_permissions up JOIN permissions p ON p.id=up.permission_id WHERE up.user_id=u.id AND p.key='candidates.manage'))
        WHERE i.id=%s AND u.is_active ORDER BY u.id<>i.scheduled_by,u.id""", (interview_id,))


def people(user_ids):
    return fetch_all('SELECT id AS user_id,email,name FROM users WHERE id=ANY(%s::uuid[]) AND is_active', (list(user_ids),))


def reason(interview_id, revision):
    row = fetch_one('SELECT reason FROM interview_changes WHERE interview_id=%s AND revision=%s', (interview_id, revision))
    return row and row['reason']


def told(interview_id):
    return fetch_one('SELECT told,told_starts_at,told_ends_at FROM interviews WHERE id=%s FOR UPDATE', (interview_id,))


def remember(interview_id, told_json, starts_at, ends_at):
    execute('UPDATE interviews SET told=%s::jsonb,told_starts_at=%s,told_ends_at=%s WHERE id=%s', (told_json, starts_at, ends_at, interview_id))


def drop_waiting(interview_id, revision):
    """Emails about an earlier version that nobody has read yet. One that is being sent right now is left alone."""
    return fetch_all("""UPDATE email_outbox SET status='failed',last_error='superseded' WHERE interview_id=%s AND interview_revision<%s
        AND status='queued' AND mail_kind<>'cancelled' AND (lease_until IS NULL OR lease_until<clock_timestamp())
        RETURNING recipient_id,mail_kind,data""", (interview_id, revision))


def history(interview_id):
    return fetch_all("""SELECT o.id,o.mail_kind AS kind,COALESCE(u.name,'Candidate') AS recipient,o.recipient_id,
        o.status,o.last_error AS error,o.created_at,o.sent_at,
        (o.status='failed' AND o.last_error<>'superseded' AND o.redacted_at IS NULL AND o.interview_revision=i.revision
            AND o.expires_at>now()) AS can_resend
        FROM email_outbox o JOIN interviews i ON i.id=o.interview_id LEFT JOIN users u ON u.id=o.recipient_id
        WHERE o.interview_id=%s AND o.last_error IS DISTINCT FROM 'superseded' ORDER BY o.created_at DESC,recipient,o.id""", (interview_id,))


def queue_again(message_id, address):
    execute("""UPDATE email_outbox SET status='queued',last_error=NULL,attempts=0,to_email=%s,created_at=now(),
        next_attempt_at=now(),lease_until=NULL WHERE id=%s AND status='failed'""", (address, message_id))

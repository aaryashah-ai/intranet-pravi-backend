from apps.common.db.queries import execute, fetch_one
from apps.common.security.fields import CANDIDATES


def has_applied(email, job_id):
    return fetch_one("""SELECT 1 AS yes FROM applications a JOIN candidates c ON c.id=a.candidate_id
        WHERE a.job_id=%s AND (c.email_hmac=%s OR lower(c.email)=%s)""",
        (job_id, CANDIDATES.lookup('email', email), email.lower())) is not None


def insert_application(candidate_id, job_id, channel, referred_by, actor_id):
    """None when they already applied for this job."""
    application = fetch_one("""INSERT INTO applications (candidate_id,job_id,channel,referred_by) VALUES (%s,%s,%s,%s)
        ON CONFLICT (candidate_id,job_id) DO NOTHING RETURNING id""", (candidate_id, job_id, channel, referred_by))
    if application is None:
        return None
    execute("INSERT INTO stage_events (application_id,to_stage,changed_by) VALUES (%s,'applied',%s)", (application['id'], actor_id))
    return application['id']

import json
from apps.common.db.queries import execute, fetch_all, fetch_one


def enqueue(*, dedupe_key, application_id, created_by, channel, to_email, subject, body, template_id=None, data=None, cc_emails=(),
            body_html=None, reply_to=None, expires_at=None, interview_id=None, interview_revision=None, recipient_id=None, mail_kind=None):
    return fetch_one("""INSERT INTO email_outbox
        (dedupe_key,application_id,created_by,channel,to_email,subject,body,template_id,data,
         body_html,reply_to,expires_at,interview_id,interview_revision,recipient_id,mail_kind,cc_emails)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)
        ON CONFLICT (dedupe_key) DO NOTHING RETURNING id""",
        (dedupe_key, application_id, created_by, channel, to_email, subject, body, template_id, json.dumps(data or {}),
         body_html, reply_to, expires_at, interview_id, interview_revision, recipient_id, mail_kind, json.dumps(list(cc_emails))))


def notify(*, dedupe_key, user_id, kind, title, link):
    # Naming the conflict column or returning the row would need read access to another user's notification.
    execute("""INSERT INTO notifications (dedupe_key,user_id,kind,title,link) VALUES (%s,%s,%s,%s,%s)
        ON CONFLICT DO NOTHING""", (dedupe_key, user_id, kind, title, link))


def about_application(application_id):
    return fetch_one("""SELECT c.full_name,j.title AS job_title FROM applications a
        JOIN candidates c ON c.id=a.candidate_id JOIN jobs j ON j.id=a.job_id WHERE a.id=%s""", (application_id,))


def inbox(user_id, unread, limit, offset):
    where = ' WHERE user_id=%s AND (NOT %s OR read_at IS NULL)'
    total = fetch_one('SELECT COUNT(*) AS n FROM notifications' + where, (user_id, unread))['n']
    items = fetch_all('SELECT id,kind,title,link,read_at,created_at FROM notifications' + where
                     + ' ORDER BY created_at DESC,id LIMIT %s OFFSET %s', (user_id, unread, limit, offset))
    return dict(items=items, total=total, limit=limit, offset=offset)


def mark_read(user_id, notification_id):
    return fetch_one('UPDATE notifications SET read_at=COALESCE(read_at,now()) WHERE id=%s AND user_id=%s RETURNING id,read_at',
                     (notification_id, user_id))


def mark_all_read(user_id, newest_id):
    """Read this notification and all before it. Later ones arrived while the person was looking, so they stay unread."""
    newest = fetch_one('SELECT created_at FROM notifications WHERE id=%s AND user_id=%s', (newest_id, user_id))
    return newest and {'read': execute('UPDATE notifications SET read_at=now() WHERE user_id=%s AND read_at IS NULL AND created_at<=%s',
                                       (user_id, newest['created_at']))}


def expire(channel, days):
    return execute("""UPDATE email_outbox SET status='failed',last_error='expired'
        WHERE status='queued' AND channel=%s AND (created_at < now()-make_interval(days=>%s) OR expires_at<=now())
        AND (lease_until IS NULL OR lease_until < clock_timestamp())""", (channel, days))


def claim(channel):
    """Take the next due message for five minutes. A crash during delivery makes it due again."""
    row = fetch_one("""UPDATE email_outbox SET attempts=attempts+1,lease_until=clock_timestamp()+interval '5 minutes'
        WHERE id=(SELECT id FROM email_outbox WHERE status='queued' AND channel=%s AND next_attempt_at<=clock_timestamp()
            AND (expires_at IS NULL OR expires_at>clock_timestamp())
            AND (lease_until IS NULL OR lease_until < clock_timestamp())
            ORDER BY next_attempt_at,id LIMIT 1 FOR UPDATE SKIP LOCKED)
        RETURNING id,to_email,cc_emails,subject,body,body_html,reply_to,application_id,interview_id,data,attempts,lease_until""", (channel,))
    return row and {**row, 'cc_emails': json.loads(row['cc_emails']), 'data': json.loads(row['data'])}


def finish(message, status, *, error=None, delay_minutes=0):
    execute("""UPDATE email_outbox SET status=%s,last_error=%s,lease_until=NULL,
        sent_at=CASE WHEN %s='sent' THEN clock_timestamp() END,
        next_attempt_at=clock_timestamp()+make_interval(mins=>%s)
        WHERE id=%s AND status='queued' AND lease_until=%s""",
        (status, error, status, delay_minutes, message['id'], message['lease_until']))

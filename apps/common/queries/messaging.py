import json
from apps.common.db.queries import execute, fetch_all, fetch_one


def enqueue(*, dedupe_key, application_id, created_by, channel, to_email, subject, body, template_id=None, data=None):
    return fetch_one("""INSERT INTO email_outbox
        (dedupe_key,application_id,created_by,channel,to_email,subject,body,template_id,data)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)
        ON CONFLICT (dedupe_key) DO NOTHING RETURNING id""",
        (dedupe_key, application_id, created_by, channel, to_email, subject, body, template_id, json.dumps(data or {})))


def notify(*, dedupe_key, user_id, kind, title, link):
    # Naming the conflict column or returning the row would need read access to another user's notification.
    execute("""INSERT INTO notifications (dedupe_key,user_id,kind,title,link) VALUES (%s,%s,%s,%s,%s)
        ON CONFLICT DO NOTHING""", (dedupe_key, user_id, kind, title, link))


def inbox(user_id, unread, limit, offset):
    where = ' WHERE user_id=%s AND (NOT %s OR read_at IS NULL)'
    total = fetch_one('SELECT COUNT(*) AS n FROM notifications' + where, (user_id, unread))['n']
    items = fetch_all('SELECT id,kind,title,link,read_at,created_at FROM notifications' + where
                     + ' ORDER BY created_at DESC,id LIMIT %s OFFSET %s', (user_id, unread, limit, offset))
    return dict(items=items, total=total, limit=limit, offset=offset)


def mark_read(user_id, notification_id):
    return fetch_one('UPDATE notifications SET read_at=COALESCE(read_at,now()) WHERE id=%s AND user_id=%s RETURNING id,read_at',
                     (notification_id, user_id))

"""Bound SQL for conversations and drafts. Every read and write names the owner, and row-level security does so again."""
import json
from uuid import uuid4

from django.db import transaction

from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.security.fields import AI_CONVERSATIONS, AI_DRAFTS, AI_MESSAGES

KEEP_DAYS = 30
KEEP_SUMMARIES_DAYS = 90
OPEN_MINUTES = 30


def create(user_id, title, permissions):
    """Everybody has one conversation, so a new one takes the place of the last."""
    delete(user_id)
    conversation_id = uuid4()
    execute('INSERT INTO ai_conversations (id,user_id,title_enc,permissions) VALUES (%s,%s,%s,%s)',
            (conversation_id, user_id, AI_CONVERSATIONS.seal(conversation_id, {'title': title})['title_enc'], sorted(permissions)))
    return conversation_id


def forget_outdated(user_id, permissions):
    """Answers can hold what somebody could see before, so a conversation goes when a permission from then is gone."""
    execute('DELETE FROM ai_conversations WHERE user_id=%s AND NOT permissions <@ %s::text[]', (user_id, sorted(permissions)))


def owned(user_id, conversation_id, permissions):
    return AI_CONVERSATIONS.open(fetch_one("""SELECT id,title_enc,updated_at FROM ai_conversations
        WHERE id=%s AND user_id=%s AND permissions <@ %s::text[]""", (conversation_id, user_id, sorted(permissions))))


def current(user_id):
    row = fetch_one('SELECT id FROM ai_conversations WHERE user_id=%s ORDER BY updated_at DESC,id LIMIT 1', (user_id,))
    return row and row['id']


def touch(user_id, conversation_id, permissions):
    execute('UPDATE ai_conversations SET updated_at=now(),permissions=%s WHERE id=%s AND user_id=%s',
            (sorted(permissions), conversation_id, user_id))


def delete(user_id):
    return execute('DELETE FROM ai_conversations WHERE user_id=%s', (user_id,))


def add_message(user_id, conversation_id, role, body):
    message_id = uuid4()
    execute('INSERT INTO ai_messages (id,conversation_id,user_id,role,body_enc) VALUES (%s,%s,%s,%s,%s)',
            (message_id, conversation_id, user_id, role, AI_MESSAGES.seal(message_id, {'body': json.dumps(body)})['body_enc']))
    return message_id


def messages(user_id, conversation_id, limit=200):
    rows = fetch_all("""SELECT * FROM (SELECT id,role,body_enc,helpful,created_at,seq FROM ai_messages
        WHERE conversation_id=%s AND user_id=%s ORDER BY seq DESC LIMIT %s) latest ORDER BY seq""", (conversation_id, user_id, limit))
    return [{**row, 'body': json.loads(row['body'])} for row in map(AI_MESSAGES.open, rows)]


def rate(user_id, message_id, helpful):
    return execute("UPDATE ai_messages SET helpful=%s WHERE id=%s AND user_id=%s AND role='assistant'", (helpful, message_id, user_id))


def create_draft(user_id, conversation_id, task, values):
    draft_id = uuid4()
    execute('INSERT INTO ai_drafts (id,conversation_id,user_id,task,values_enc) VALUES (%s,%s,%s,%s,%s)',
            (draft_id, conversation_id, user_id, task, AI_DRAFTS.seal(draft_id, {'values': json.dumps(values)})['values_enc']))
    return draft(user_id, draft_id)


def _draft(row):
    if row is None:
        return None
    row = AI_DRAFTS.open(row)
    return {**row, 'values': json.loads(row['values'])}


DRAFT = f"""SELECT id,conversation_id,user_id,task,values_enc,version,
    CASE WHEN status='open' AND updated_at < now() - interval '{OPEN_MINUTES} minutes' THEN 'expired' ELSE status END AS status
    FROM ai_drafts """


def draft(user_id, draft_id, lock=False):
    return _draft(fetch_one(DRAFT + 'WHERE id=%s AND user_id=%s' + (' FOR UPDATE' if lock else ''), (draft_id, user_id)))


def open_draft(user_id, conversation_id):
    row = _draft(fetch_one(DRAFT + 'WHERE conversation_id=%s AND user_id=%s ORDER BY created_at DESC,id LIMIT 1', (conversation_id, user_id)))
    return row if row and row['status'] == 'open' else None


def save_draft(row, values):
    """Every change is a new version, so an old card on the screen can no longer be confirmed."""
    execute('UPDATE ai_drafts SET values_enc=%s,version=version+1,updated_at=now() WHERE id=%s AND user_id=%s',
            (AI_DRAFTS.seal(row['id'], {'values': json.dumps(values)})['values_enc'], row['id'], row['user_id']))
    return draft(row['user_id'], row['id'])


def close_draft(row, status):
    execute('UPDATE ai_drafts SET status=%s,updated_at=now() WHERE id=%s AND user_id=%s', (status, row['id'], row['user_id']))


def close_others(user_id, conversation_id):
    execute("UPDATE ai_drafts SET status='cancelled' WHERE user_id=%s AND conversation_id=%s AND status='open'", (user_id, conversation_id))


@transaction.atomic
def prune():
    conversations = execute(f"""DELETE FROM ai_conversations c WHERE updated_at < now() - interval '{KEEP_DAYS} days'
        OR NOT permissions <@ ARRAY(SELECT p.key FROM user_permissions up JOIN permissions p ON p.id=up.permission_id WHERE up.user_id=c.user_id)""")
    drafts = execute("DELETE FROM ai_drafts WHERE status<>'done' AND updated_at < now() - interval '1 day'")
    execute("DELETE FROM ai_drafts WHERE conversation_id IS NULL AND updated_at < now() - %s * interval '1 day'", (KEEP_DAYS,))
    execute("DELETE FROM ai_tool_calls WHERE at < now() - interval '1 year'")
    execute("DELETE FROM ai_usage WHERE day < current_date - 366")
    # Hiring for a job is mostly over by then. Whoever asks later gets a new one.
    summaries = execute("DELETE FROM ai_summaries WHERE created_at < now() - %s * interval '1 day'", (KEEP_SUMMARIES_DAYS,))
    return conversations, drafts, summaries

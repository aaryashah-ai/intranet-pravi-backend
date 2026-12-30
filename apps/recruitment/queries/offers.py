"""Offer calls, offer emails and joining."""
from apps.common.db.queries import execute, fetch_all, fetch_one


def add_call(application_id, actor_id, outcome):
    return fetch_one('INSERT INTO offer_calls (application_id,called_by,outcome) VALUES (%s,%s,%s) RETURNING id',
                     (application_id, actor_id, outcome))['id']


def calls(application_id):
    return fetch_all('SELECT called_by,called_at,outcome FROM offer_calls WHERE application_id=%s ORDER BY id DESC', (application_id,))


def last_email(application_id):
    return fetch_one("""SELECT id,status FROM email_outbox WHERE application_id=%s AND dedupe_key LIKE 'offer:%%'
        ORDER BY created_at DESC,id LIMIT 1""", (application_id,))


def count_emails(application_id):
    return fetch_one("SELECT COUNT(*) AS n FROM email_outbox WHERE application_id=%s AND dedupe_key LIKE 'offer:%%'", (application_id,))['n']


def set_joining(application_id, joining_on, joined):
    execute("""UPDATE applications SET joining_on=%s,joined_at=CASE WHEN %s THEN now() END,updated_at=now() WHERE id=%s""",
            (joining_on, joined, application_id))

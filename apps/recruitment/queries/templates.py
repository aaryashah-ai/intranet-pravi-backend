from apps.common.db.queries import execute, fetch_all, fetch_one

KEYS = "key ~ '^(candidate_rejection|candidate_on_hold|offer)(_[a-z0-9]+)*$'"
# The first part of the dedupe key says what a message was about: rejection, on_hold or offer.
MESSAGE = "SELECT *, split_part(dedupe_key, ':', 1) AS kind FROM email_outbox"


def page(active_only):
    return fetch_all(f'SELECT * FROM email_templates WHERE {KEYS} AND (NOT %s OR is_active) ORDER BY name,id', (active_only,))


def get(template_id):
    return fetch_one(f'SELECT * FROM email_templates WHERE id=%s AND {KEYS}', (template_id,))


def create(values, actor_id):
    return fetch_one('INSERT INTO email_templates (key,name,subject,body,updated_by) VALUES (%s,%s,%s,%s,%s) RETURNING *',
                     (values['key'], values['name'], values['subject'], values['body'], actor_id))


def update(template_id, values, actor_id):
    execute('UPDATE email_templates SET name=%s,subject=%s,body=%s,is_active=%s,updated_by=%s,updated_at=now() WHERE id=%s',
            (values['name'], values['subject'], values['body'], values['is_active'], actor_id, template_id))


def step_episode(application_id, step):
    """The latest move to this step. Each one allows one email."""
    return fetch_one('SELECT id FROM stage_events WHERE application_id=%s AND to_stage=%s ORDER BY id DESC LIMIT 1', (application_id, step))


def outbox_by_key(key):
    return fetch_one('SELECT * FROM email_outbox WHERE dedupe_key=%s', (key,))


def message(message_id, application_id):
    return fetch_one(MESSAGE + ' WHERE id=%s AND application_id=%s', (message_id, application_id))


def messages(application_id, limit, offset):
    where = " WHERE application_id=%s AND split_part(dedupe_key, ':', 1) IN ('rejection', 'on_hold', 'offer')"
    total = fetch_one('SELECT COUNT(*) AS n FROM email_outbox' + where, (application_id,))['n']
    items = fetch_all(MESSAGE + where + ' ORDER BY created_at DESC,id LIMIT %s OFFSET %s', (application_id, limit, offset))
    return dict(items=items, total=total, limit=limit, offset=offset)

from apps.common.db.queries import execute, fetch_all, fetch_one


def page(active_only):
    return fetch_all("SELECT * FROM email_templates WHERE key ~ '^(candidate_rejection|offer)(_[a-z0-9]+)*$' AND (NOT %s OR is_active) ORDER BY name,id", (active_only,))


def get(template_id):
    return fetch_one("SELECT * FROM email_templates WHERE id=%s AND key ~ '^(candidate_rejection|offer)(_[a-z0-9]+)*$'", (template_id,))


def create(values, actor_id):
    return fetch_one('INSERT INTO email_templates (key,name,subject,body,updated_by) VALUES (%s,%s,%s,%s,%s) RETURNING *',
                     (values['key'], values['name'], values['subject'], values['body'], actor_id))


def update(template_id, values, actor_id):
    execute('UPDATE email_templates SET name=%s,subject=%s,body=%s,is_active=%s,updated_by=%s,updated_at=now() WHERE id=%s',
            (values['name'], values['subject'], values['body'], values['is_active'], actor_id, template_id))


def rejection_episode(application_id):
    return fetch_one("SELECT id FROM stage_events WHERE application_id=%s AND to_stage='rejected' ORDER BY id DESC LIMIT 1", (application_id,))


def outbox_by_key(key):
    return fetch_one('SELECT * FROM email_outbox WHERE dedupe_key=%s', (key,))


def message(message_id, application_id):
    return fetch_one('SELECT * FROM email_outbox WHERE id=%s AND application_id=%s', (message_id, application_id))


def messages(application_id, limit, offset):
    where = " WHERE application_id=%s AND (dedupe_key LIKE 'rejection:%%' OR dedupe_key LIKE 'offer:%%')"
    total = fetch_one('SELECT COUNT(*) AS n FROM email_outbox' + where, (application_id,))['n']
    items = fetch_all('SELECT * FROM email_outbox' + where + ' ORDER BY created_at DESC,id LIMIT %s OFFSET %s', (application_id, limit, offset))
    return dict(items=items, total=total, limit=limit, offset=offset)

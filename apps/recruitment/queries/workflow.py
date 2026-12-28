import json
from apps.common.db.queries import execute, fetch_all, fetch_one


def settings():
    return fetch_one('SELECT main_reviewer_id,helper_reviewer_id,review_hours,screening_call FROM settings WHERE singleton')


def update_settings(values, actor_id):
    execute("""UPDATE settings SET main_reviewer_id=%s,helper_reviewer_id=%s,review_hours=%s,
        screening_call=%s,updated_by=%s,updated_at=now() WHERE singleton""",
        (values['main_reviewer_id'], values['helper_reviewer_id'], values['review_hours'], values['screening_call'], actor_id))


def reviewer(employee_id, today):
    return fetch_one("""SELECT e.id,e.user_id,u.email FROM employees e JOIN users u ON u.id=e.user_id
        WHERE e.id=%s AND u.is_active AND e.joined_on<=%s AND (e.left_on IS NULL OR e.left_on>%s)
        AND EXISTS (SELECT 1 FROM user_permissions up JOIN permissions p ON p.id=up.permission_id
            WHERE up.user_id=u.id AND p.key='reviews.do')""", (employee_id, today, today))


def lock_application(application_id):
    return fetch_one('SELECT * FROM applications WHERE id=%s FOR UPDATE', (application_id,))


def change_stage(application_id, old_stage, new_stage, actor_id, reason):
    execute('UPDATE applications SET stage=%s,updated_at=now() WHERE id=%s', (new_stage, application_id))
    return fetch_one('INSERT INTO stage_events (application_id,from_stage,to_stage,changed_by,reason) VALUES (%s,%s,%s,%s,%s) RETURNING id',
                     (application_id, old_stage, new_stage, actor_id, reason))['id']


def withdraw_pending(application_id):
    execute("UPDATE reviews SET status='withdrawn' WHERE application_id=%s AND status='pending'", (application_id,))


def pool(job_id):
    return fetch_all("""SELECT a.id,a.job_id,a.stage,r.id AS review_id,r.reviewer_id,r.due_at FROM applications a
        LEFT JOIN reviews r ON r.application_id=a.id AND r.status='pending'
        WHERE a.job_id=%s AND a.stage IN ('applied','in_review') ORDER BY a.applied_at,a.id""", (job_id,))


def pending(application_id):
    return fetch_one("SELECT * FROM reviews WHERE application_id=%s AND status='pending'", (application_id,))


def insert_review(application_id, reviewer_id, actor_id, batch_id, hours):
    return fetch_one("""INSERT INTO reviews (application_id,reviewer_id,assigned_by,assigned_at,due_at,batch_id)
        SELECT %s,%s,%s,assigned_time,assigned_time+(%s * interval '1 hour'),%s
        FROM (SELECT clock_timestamp() AS assigned_time) AS moment RETURNING *""",
        (application_id, reviewer_id, actor_id, hours, batch_id))


def review(review_id):
    return fetch_one('SELECT * FROM reviews WHERE id=%s', (review_id,))


def owned_review(review_id, user_id):
    return fetch_one('SELECT r.* FROM reviews r JOIN employees e ON e.id=r.reviewer_id WHERE r.id=%s AND e.user_id=%s', (review_id, user_id))


def finish_review(review_id, decision, suggested_job_id, reason):
    execute("UPDATE reviews SET status='done',decision=%s,suggested_job_id=%s,reason=%s,decided_at=now() WHERE id=%s",
            (decision, suggested_job_id, reason, review_id))


def review_page(actor, status, limit, offset):
    # A participation endpoint always returns the caller's own queue, even for administrators.
    where = ' WHERE e.user_id=%s AND (%s::text IS NULL OR r.status=%s)'
    params = (actor.id, status, status)
    total = fetch_one('SELECT COUNT(*) AS n FROM reviews r JOIN employees e ON e.id=r.reviewer_id' + where, params)['n']
    items = fetch_all('SELECT r.* FROM reviews r JOIN employees e ON e.id=r.reviewer_id' + where
                     + ' ORDER BY r.due_at,r.id LIMIT %s OFFSET %s', (*params, limit, offset))
    return dict(items=items, total=total, limit=limit, offset=offset)


def move_job(application_id, candidate_id, from_job_id, to_job_id, actor_id):
    conflict = fetch_one('SELECT id FROM applications WHERE candidate_id=%s AND job_id=%s AND id<>%s', (candidate_id, to_job_id, application_id))
    if conflict:
        return False
    execute('INSERT INTO application_job_moves (application_id,from_job_id,to_job_id,moved_by,moved_at) VALUES (%s,%s,%s,%s,clock_timestamp())',
            (application_id, from_job_id, to_job_id, actor_id))
    execute('UPDATE applications SET job_id=%s,updated_at=now() WHERE id=%s', (to_job_id, application_id))
    return True


def history(application_id):
    return {
        'stages': fetch_all('SELECT * FROM stage_events WHERE application_id=%s ORDER BY id', (application_id,)),
        'job_moves': fetch_all('SELECT * FROM application_job_moves WHERE application_id=%s ORDER BY sequence', (application_id,)),
    }


def review_jobs(limit, offset):
    where = " FROM jobs j JOIN departments d ON d.id=j.department_id WHERE j.status='open' AND d.is_active"
    total = fetch_one('SELECT COUNT(*) AS n' + where)['n']
    items = fetch_all('SELECT j.id,j.title,j.department_id,j.location' + where + ' ORDER BY j.title,j.id LIMIT %s OFFSET %s', (limit, offset))
    return dict(items=items, total=total, limit=limit, offset=offset)


def overdue(limit):
    return fetch_all("""SELECT r.* FROM reviews r JOIN applications a ON a.id=r.application_id
        WHERE r.status='pending' AND r.reminded_at IS NULL AND r.due_at<=now() AND a.stage='in_review'
        ORDER BY r.due_at,r.id LIMIT %s FOR UPDATE OF r SKIP LOCKED""", (limit,))


def hr_recipients():
    return fetch_all("""SELECT u.id AS user_id,u.email FROM users u WHERE u.is_active
        AND EXISTS (SELECT 1 FROM user_permissions up JOIN permissions p ON p.id=up.permission_id
            WHERE up.user_id=u.id AND p.key='reviews.assign') ORDER BY u.id""")


def mark_reminded(review_id):
    execute('UPDATE reviews SET reminded_at=now() WHERE id=%s', (review_id,))


def command(actor_id, operation, request_id):
    row = fetch_one('SELECT payload_hash,result FROM recruitment_commands WHERE actor_id=%s AND operation=%s AND request_id=%s',
                    (actor_id, operation, request_id))
    # Django's PostgreSQL connection deliberately returns raw JSON strings for raw cursors.
    if row and isinstance(row['result'], str):
        row['result'] = json.loads(row['result'])
    return row


def save_command(actor_id, operation, request_id, payload_hash, result, application_id):
    execute('INSERT INTO recruitment_commands (actor_id,operation,request_id,payload_hash,result,application_id) VALUES (%s,%s,%s,%s,%s::jsonb,%s)',
            (actor_id, operation, request_id, payload_hash, json.dumps(result, default=str), application_id))

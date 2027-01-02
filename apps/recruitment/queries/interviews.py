"""Bound SQL for interview persistence; authorization lives in the service layer."""
import json
from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.people.services.common import today
from apps.recruitment.queries.applications import application_scope


def decoded(row):
    if row:
        for key in ('questions', 'form_snapshot', 'answers', 'follow_ups', 'question', 'answer'):
            if isinstance(row.get(key), str):
                row[key] = json.loads(row[key])
    return row


def configuration():
    row = fetch_one('SELECT reminder_time FROM settings WHERE singleton')
    row['rounds'] = [decoded(r) for r in fetch_all('SELECT position,name,questions FROM interview_rounds ORDER BY position')]
    return row


def round_config(position):
    return decoded(fetch_one('SELECT id,position,name,questions FROM interview_rounds WHERE position=%s', (position,)))


def update_questions(position, questions, actor_id):
    execute('UPDATE interview_rounds SET questions=%s::jsonb,updated_by=%s,updated_at=now() WHERE position=%s',
            (json.dumps(questions),actor_id,position))


def job_forms(job_id):
    """The rounds a job has its own questions for, by position."""
    rows = fetch_all('SELECT position,questions FROM job_feedback_forms WHERE job_id=%s ORDER BY position', (job_id,))
    return {row['position']: decoded(row)['questions'] for row in rows}


def save_job_form(job_id, position, questions, actor_id):
    execute("""INSERT INTO job_feedback_forms(job_id,position,questions,updated_by) VALUES (%s,%s,%s::jsonb,%s)
        ON CONFLICT(job_id,position) DO UPDATE SET questions=EXCLUDED.questions,updated_by=EXCLUDED.updated_by,updated_at=now()""",
        (job_id,position,json.dumps(questions),actor_id))


def drop_job_form(job_id, position):
    execute('DELETE FROM job_feedback_forms WHERE job_id=%s AND position=%s', (job_id,position))


def copy_job_forms(from_job_id, job_id, actor_id):
    execute("""INSERT INTO job_feedback_forms(job_id,position,questions,updated_by)
        SELECT %s,position,questions,%s FROM job_feedback_forms WHERE job_id=%s""", (job_id,actor_id,from_job_id))


def scheduler(user_id):
    return fetch_one('SELECT id AS user_id,email FROM users WHERE id=%s AND is_active', (user_id,))


def holiday(day):
    return fetch_one('SELECT id FROM holidays WHERE day=%s', (day,))


def configure(payload, actor_id):
    # Replace configuration only; interviews retain their own snapshots.
    execute('DELETE FROM interview_rounds')
    for position, item in enumerate(payload.rounds, 1):
        execute('INSERT INTO interview_rounds(position,name,questions,updated_by) VALUES (%s,%s,%s::jsonb,%s)',
                (position, item.name, json.dumps([q.model_dump(mode='json') for q in item.questions]), actor_id))
    execute('UPDATE settings SET reminder_time=%s,skip_needs_approval=true,updated_by=%s,updated_at=now() WHERE singleton',
            (payload.reminder_time, actor_id))


def employee(employee_id):
    return fetch_one("""SELECT e.id,e.user_id,e.meeting_provider,u.email,u.role FROM employees e JOIN users u ON u.id=e.user_id
        WHERE e.id=%s AND u.is_active AND e.joined_on<=%s
        AND (e.left_on IS NULL OR e.left_on>%s)
        AND EXISTS(SELECT 1 FROM user_permissions up JOIN permissions p ON p.id=up.permission_id
        WHERE up.user_id=u.id AND p.key='my_interview_feedback.create')""", (employee_id,today(),today()))


def own_employee(user_id):
    return fetch_one('SELECT id FROM employees WHERE user_id=%s', (user_id,))


def get(interview_id):
    return decoded(fetch_one('SELECT * FROM interviews WHERE id=%s', (interview_id,)))


def panel(interview_id):
    return fetch_all('SELECT e.id,e.user_id,u.email,u.name,u.role FROM interview_panel p JOIN employees e ON e.id=p.interviewer_id JOIN users u ON u.id=e.user_id WHERE p.interview_id=%s ORDER BY p.id', (interview_id,))


def for_application(application_id):
    return [decoded(r) for r in fetch_all('SELECT * FROM interviews WHERE application_id=%s ORDER BY round,starts_at,id', (application_id,))]


# Only people at these steps show their rounds in a list. For others the rounds are read when somebody opens them.
LISTED = ('schedule_pending', 'scheduled', 'feedback_pending', 'feedback_submitted', 'on_hold')


def listed(actor, every, limit, offset):
    """Booked rounds of many candidates at once, in a fixed number of queries. Without "every", only the actor's own."""
    scope, params = application_scope(actor)
    rows = f"""FROM interviews i JOIN applications a ON a.id=i.application_id
        CROSS JOIN LATERAL (SELECT EXISTS(SELECT 1 FROM interview_panel p JOIN employees e ON e.id=p.interviewer_id
            WHERE p.interview_id=i.id AND e.user_id=%s) AS mine) own
        WHERE i.status='scheduled' AND a.step=ANY(%s) AND (%s OR own.mine) AND ({scope})"""
    params = (actor.id, list(LISTED), every, *params)
    total = fetch_one('SELECT COUNT(*) AS n ' + rows, params)['n']
    items = fetch_all(f"""SELECT i.id,i.application_id,i.round,i.starts_at,i.ends_at,i.provider,i.meeting_link,i.revision,
        i.integration_status,i.took_place,i.feedback_required,own.mine,
        CASE WHEN own.mine THEN i.form_snapshot ELSE '[]'::jsonb END AS form_snapshot,
        ARRAY(SELECT p.interviewer_id FROM interview_panel p WHERE p.interview_id=i.id ORDER BY p.id) AS panel_ids,
        (SELECT jsonb_build_object('id',f.id,'result',f.result,'confidential',f.confidential)
            FROM feedback f WHERE f.interview_id=i.id)::text AS feedback
        {rows} ORDER BY i.application_id,i.round,i.id LIMIT %s OFFSET %s""", (*params, limit, offset))
    for row in items:
        row['feedback'] = row['feedback'] and json.loads(row['feedback'])
    return total, [decoded(row) for row in items]


def skips_of(interview_ids):
    return fetch_all('SELECT * FROM feedback_skips WHERE interview_id=ANY(%s::uuid[]) ORDER BY requested_at,id', (interview_ids,))


def access_of(feedback_ids):
    return fetch_all("""SELECT feedback_id,manager_id,status FROM feedback_access WHERE feedback_id=ANY(%s::uuid[])
        ORDER BY requested_at,id""", (feedback_ids,))


def feedback(interview_id):
    return decoded(fetch_one('SELECT * FROM feedback WHERE interview_id=%s', (interview_id,)))


def feedback_reference(feedback_id):
    return fetch_one('SELECT interview_id FROM feedback WHERE id=%s', (feedback_id,))


def set_confidential(feedback_id, value):
    execute('UPDATE feedback SET confidential=%s WHERE id=%s', (value,feedback_id))


def excused(interview_id):
    return fetch_one("SELECT id FROM feedback_skips WHERE interview_id=%s AND status IN ('approved','excused') LIMIT 1", (interview_id,))


def insert(application_id, payload, snapshot, required, provider, actor_id):
    row = fetch_one('''INSERT INTO interviews(application_id,round,round_name,starts_at,ends_at,provider,scheduled_by,form_snapshot,feedback_required)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s) RETURNING id''',
        (application_id,payload.round,snapshot['name'],payload.starts_at,payload.ends_at,provider,actor_id,json.dumps(snapshot['questions']),required))
    for employee_id in payload.panel_ids:
        execute('INSERT INTO interview_panel(interview_id,interviewer_id) VALUES (%s,%s)', (row['id'],employee_id))
    return get(row['id'])


def change(interview, actor_id, action, reason=None, old=None):
    execute('''INSERT INTO interview_changes(interview_id,actor_id,action,reason,old_starts_at,old_ends_at,starts_at,ends_at,revision)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
        (interview['id'],actor_id,action,reason,(old or {}).get('starts_at'),(old or {}).get('ends_at'),interview['starts_at'],interview['ends_at'],interview['revision']))


def history(interview_id):
    return fetch_all('SELECT * FROM interview_changes WHERE interview_id=%s ORDER BY revision', (interview_id,))


def reschedule(interview_id, payload):
    execute("""UPDATE interviews SET starts_at=%s,ends_at=%s,reschedule_reason=%s,revision=revision+1,
        integration_status='pending',sync_attempts=0,sync_error=NULL,next_sync_at=now() WHERE id=%s""", (payload.starts_at,payload.ends_at,payload.reason,interview_id))


def replace_panel(interview_id, employee_ids):
    execute('DELETE FROM interview_panel WHERE interview_id=%s AND NOT interviewer_id=ANY(%s::uuid[])', (interview_id,list(employee_ids)))
    for employee_id in employee_ids:
        execute('INSERT INTO interview_panel(interview_id,interviewer_id) VALUES (%s,%s) ON CONFLICT DO NOTHING', (interview_id,employee_id))


def require_feedback(interview_id, required):
    execute('UPDATE interviews SET feedback_required=%s WHERE id=%s', (required,interview_id))


def cancel(interview_id):
    execute("""UPDATE interviews SET status='cancelled',revision=revision+1,integration_status='pending',
        sync_attempts=0,sync_error=NULL,next_sync_at=now() WHERE id=%s""", (interview_id,))


def confirm(interview_id, took_place, actor_id):
    execute('UPDATE interviews SET took_place=%s,confirmed_by=%s,confirmed_at=now() WHERE id=%s', (took_place,actor_id,interview_id))


def conflict(panel_ids, starts_at, ends_at, exclude=None):
    return fetch_one("""SELECT i.id FROM interviews i JOIN interview_panel p ON p.interview_id=i.id
        WHERE p.interviewer_id=ANY(%s::uuid[]) AND i.status='scheduled' AND i.starts_at<%s AND i.ends_at>%s
        AND (%s::uuid IS NULL OR i.id<>%s) LIMIT 1""", (list(panel_ids),ends_at,starts_at,exclude,exclude))


def submit(interview_id, employee_id, payload):
    return fetch_one('''INSERT INTO feedback(interview_id,submitted_by,answers,note,result,confidential)
        VALUES (%s,%s,%s::jsonb,%s,%s,%s) RETURNING id''',
        (interview_id,employee_id,json.dumps([a.model_dump(mode='json') for a in payload.answers]),payload.note,payload.result,payload.confidential))


def skip(skip_id):
    return fetch_one('SELECT * FROM feedback_skips WHERE id=%s', (skip_id,))


def skips(interview_id):
    return fetch_all('SELECT * FROM feedback_skips WHERE interview_id=%s ORDER BY requested_at,id', (interview_id,))


def request_skip(interview_id, actor_id, reason):
    return fetch_one('INSERT INTO feedback_skips(interview_id,asked_by,reason) VALUES (%s,%s,%s) RETURNING id', (interview_id,actor_id,reason))


def decide_skip(skip_id, status, actor_id):
    execute('UPDATE feedback_skips SET status=%s,decided_by=%s,decided_at=now() WHERE id=%s', (status,actor_id,skip_id))


def skip_reason(skip_id, reason):
    execute('UPDATE feedback_skips SET decision_reason=%s WHERE id=%s', (reason,skip_id))


def decline_pending(interview_id, actor_id):
    execute("UPDATE feedback_skips SET status='declined',decided_by=%s,decided_at=now() WHERE interview_id=%s AND status='pending'", (actor_id,interview_id))


def manager_on_application(application_id, manager_id):
    return fetch_one('''SELECT e.id,e.user_id FROM employees e JOIN users u ON u.id=e.user_id
        JOIN applications a ON a.id=%s JOIN jobs j ON j.id=a.job_id
        WHERE e.id=%s AND u.is_active AND e.joined_on<=%s AND (e.left_on IS NULL OR e.left_on>%s)
        AND (j.hiring_manager_id=e.id OR EXISTS (
        SELECT 1 FROM interviews i JOIN interview_panel p ON p.interview_id=i.id
        JOIN employees pe ON pe.id=p.interviewer_id
        WHERE i.application_id=a.id AND i.status='scheduled' AND pe.manager_id=e.id))''', (application_id,manager_id,today(),today()))


PENDING_SKIPS = ''' FROM feedback_skips s JOIN interviews i ON i.id=s.interview_id
        WHERE s.status='pending' AND i.status='scheduled'
        AND NOT EXISTS(SELECT 1 FROM feedback f WHERE f.interview_id=i.id)
        AND NOT EXISTS(SELECT 1 FROM feedback_skips done WHERE done.interview_id=i.id AND done.status IN ('approved','excused'))'''


def pending_skips(limit, offset):
    return fetch_all('SELECT s.*' + PENDING_SKIPS + ' ORDER BY s.requested_at,s.id LIMIT %s OFFSET %s', (limit,offset))


def count_pending_skips():
    return fetch_one('SELECT COUNT(*) AS n' + PENDING_SKIPS)['n']


def access_list(feedback_id):
    return fetch_all('SELECT id,manager_id,status,requested_at,decided_by,decided_at FROM feedback_access WHERE feedback_id=%s ORDER BY requested_at,id', (feedback_id,))


def decision_recipients(super_only=False):
    return fetch_all('''SELECT u.id AS user_id,u.email FROM users u WHERE u.is_active AND
        ((%s AND u.role='super_admin') OR (NOT %s AND EXISTS(SELECT 1 FROM user_permissions up
        JOIN permissions p ON p.id=up.permission_id WHERE up.user_id=u.id AND p.key='confidential_feedback.update')))''', (super_only,super_only))


def access(feedback_id, employee_id):
    return fetch_one('SELECT * FROM feedback_access WHERE feedback_id=%s AND manager_id=%s', (feedback_id,employee_id))


def set_access(feedback_id, employee_id, status, actor_id=None):
    return fetch_one('''INSERT INTO feedback_access(feedback_id,manager_id,status,decided_by,decided_at)
        VALUES (%s,%s,%s,%s,CASE WHEN %s::uuid IS NULL THEN NULL ELSE now() END)
        ON CONFLICT(feedback_id,manager_id) DO UPDATE SET status=EXCLUDED.status,
        requested_at=CASE WHEN EXCLUDED.status='pending' THEN now() ELSE feedback_access.requested_at END,
        decided_by=EXCLUDED.decided_by,decided_at=EXCLUDED.decided_at RETURNING id,status''',
        (feedback_id,employee_id,status,actor_id,actor_id))


def extra(extra_id):
    return decoded(fetch_one('SELECT * FROM feedback_questions_extra WHERE id=%s', (extra_id,)))


def extras(feedback_id):
    return [decoded(r) for r in fetch_all('SELECT * FROM feedback_questions_extra WHERE feedback_id=%s ORDER BY requested_at,id', (feedback_id,))]


def request_extra(feedback_id, question, actor_id):
    return fetch_one('INSERT INTO feedback_questions_extra(feedback_id,question,requested_by) VALUES (%s,%s::jsonb,%s) RETURNING id',
                     (feedback_id,json.dumps(question.model_dump(mode='json')),actor_id))


def answer_extra(extra_id, value, employee_id):
    execute('UPDATE feedback_questions_extra SET answer=%s::jsonb,answered_by=%s,answered_at=now() WHERE id=%s',
            (json.dumps(value),employee_id,extra_id))


# The interview is over, and its form is neither filled in nor excused. Needs interviews i and applications a.
MISSING = """i.status='scheduled' AND i.feedback_required AND a.step IN ('scheduled','feedback_pending') AND a.round=i.round
        AND NOT EXISTS(SELECT 1 FROM feedback f WHERE f.interview_id=i.id)
        AND NOT EXISTS(SELECT 1 FROM feedback_skips s WHERE s.interview_id=i.id AND s.status IN ('approved','excused'))"""


def reminder_rows(user_id=None, ended_by=None):
    return fetch_all(f'''SELECT i.id,i.application_id,i.round,i.round_name,i.starts_at,e.user_id,u.email,u.name,c.full_name,j.title AS job_title FROM interviews i
        JOIN applications a ON a.id=i.application_id JOIN candidates c ON c.id=a.candidate_id JOIN jobs j ON j.id=a.job_id JOIN interview_panel p ON p.interview_id=i.id
        JOIN employees e ON e.id=p.interviewer_id JOIN users u ON u.id=e.user_id
        WHERE {MISSING} AND i.ends_at<=COALESCE(%s,now())
        AND u.is_active AND u.role<>'super_admin' AND e.joined_on<=%s
        AND (e.left_on IS NULL OR e.left_on>%s)
        AND EXISTS(SELECT 1 FROM user_permissions up JOIN permissions pm ON pm.id=up.permission_id
        WHERE up.user_id=u.id AND pm.key='my_interview_feedback.create')
        AND (%s::uuid IS NULL OR e.user_id=%s)
        ORDER BY e.user_id,i.starts_at,i.id''', (ended_by,today(),today(),user_id,user_id))


# The column that says each was told about an interview: the super admin and admins, the job's manager, its HR owner.
ALERTED = {'admin': 'feedback_alerted_at', 'manager': 'manager_alerted_at', 'hr': 'hr_alerted_at'}


def overdue_feedback(ended_by, level='admin'):
    """Interviews without feedback that this level was not told about. Locked, so two runs never alert twice."""
    column = ALERTED[level]
    return fetch_all(f'''SELECT i.id,i.application_id,i.round_name,i.starts_at,c.full_name,j.title AS job_title,
        j.hiring_manager_id,j.hr_owner_id,
        (SELECT string_agg(u.name,' and ' ORDER BY p.id) FROM interview_panel p JOIN employees e ON e.id=p.interviewer_id
            JOIN users u ON u.id=e.user_id WHERE p.interview_id=i.id) AS interviewers
        FROM interviews i JOIN applications a ON a.id=i.application_id JOIN candidates c ON c.id=a.candidate_id JOIN jobs j ON j.id=a.job_id
        WHERE {MISSING} AND i.ends_at<=%s AND (i.{column} IS NULL OR i.{column}<i.ends_at)
        ORDER BY i.starts_at,i.id FOR UPDATE OF i''', (ended_by,))


def feedback_alerted(interview_ids, moment, level='admin'):
    execute(f'UPDATE interviews SET {ALERTED[level]}=%s WHERE id=ANY(%s::uuid[])', (moment,interview_ids))


def job_people(level, ids):
    """Who these jobs name as manager (an employee) or HR owner (an account), while they work here. key is the id the job holds."""
    key = 'e.id' if level == 'manager' else 'u.id'
    return fetch_all(f'''SELECT {key} AS key,u.id AS user_id,u.email,u.name FROM users u LEFT JOIN employees e ON e.user_id=u.id
        WHERE {key}=ANY(%s::uuid[]) AND u.is_active AND (e.left_on IS NULL OR e.left_on>%s) ORDER BY u.id''', (ids, today()))


def admins():
    """Super admins first, the oldest account before the others. Admins only if they may see candidates."""
    return fetch_all("""SELECT u.id AS user_id,u.email,u.name,u.role FROM users u LEFT JOIN employees e ON e.user_id=u.id
        WHERE u.is_active AND (e.left_on IS NULL OR e.left_on>%s) AND (u.role='super_admin' OR (u.role='admin' AND EXISTS(
            SELECT 1 FROM user_permissions up JOIN permissions p ON p.id=up.permission_id WHERE up.user_id=u.id AND p.key='candidates.read')))
        ORDER BY u.role<>'super_admin',u.created_at,u.id""", (today(),))

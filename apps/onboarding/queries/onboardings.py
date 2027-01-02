"""New joiners, their answers and the state of their accounts."""
import json
from dataclasses import replace
from uuid import uuid4

from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.security.fields import CANDIDATES, ONBOARDING_ANSWERS, ONBOARDINGS

# The first password is opened only where it is used.
CONTACT = replace(ONBOARDINGS, columns={'contact_email': str})
OPEN = "('creating','needs_help','sent','to_verify','sent_back')"
# Whoever started somebody may have left, or lost the access. Then all of HR looks after it.
IN_CHARGE = """(h.is_active AND EXISTS (SELECT 1 FROM user_permissions hp JOIN permissions p ON p.id=hp.permission_id
    WHERE hp.user_id=h.id AND p.key='onboarding.update'))"""
COLUMNS = f"""o.id,o.application_id,o.is_practice,o.status,o.full_name,o.contact_email_enc,o.contact_email_hmac,o.job_title,
    COALESCE(a.joining_on,o.joining_on) AS joining_on,o.team_id,t.name AS team_name,o.manager_id,mu.name AS manager_name,
    o.due_on,o.hr_id,h.name AS hr_name,h.email AS hr_email,{IN_CHARGE} AS hr_in_charge,o.link_version,o.link_until,o.submitted_at,o.reminders,
    o.reminded_on,o.company_email,o.role,o.google_by_hand,o.google_id,o.attempts,o.problem,o.verified_by,o.verified_at,o.done_at,o.employee_id,
    o.stopped_at,o.cleared_at,o.created_at,l.id AS user_id,l.is_active AS login_is_active,
    EXISTS (SELECT 1 FROM google_identities g WHERE g.user_id=l.id) AS has_signed_in"""
FROM = """ FROM onboardings o LEFT JOIN applications a ON a.id=o.application_id LEFT JOIN teams t ON t.id=o.team_id
    LEFT JOIN employees m ON m.id=o.manager_id LEFT JOIN users mu ON mu.id=m.user_id JOIN users h ON h.id=o.hr_id
    LEFT JOIN users l ON l.onboarding_id=o.id """
DONE = "(x.value_enc IS NOT NULL OR x.later_on IS NOT NULL OR EXISTS (SELECT 1 FROM onboarding_files f WHERE f.answer_id=x.id AND f.removed_at IS NULL))"
ANSWER = """x.id,x.onboarding_id,x.fills,x.form_name AS form,x.label,x.help,x.kind,x.choices,x.is_required,x.may_come_later,x.max_files,x.value_enc,
    x.later_on,x.state,x.reason,x.checked_by,x.checked_at,x.changed_at"""


def everyone():
    return fetch_all(f"""SELECT o.id,o.application_id,o.is_practice,o.status,o.full_name,o.job_title,COALESCE(a.joining_on,o.joining_on) AS joining_on,
        o.due_on,o.problem,o.submitted_at,o.company_email,o.google_id,o.created_at,o.employee_id,
        (SELECT COUNT(*) FROM onboarding_answers x WHERE x.onboarding_id=o.id AND x.is_required) AS required,
        (SELECT COUNT(*) FROM onboarding_answers x WHERE x.onboarding_id=o.id AND x.is_required AND {DONE}) AS answered {FROM}
        ORDER BY o.status IN ('done','stopped'),COALESCE(a.joining_on,o.joining_on) NULLS LAST,o.created_at,o.id""")


def teams():
    return fetch_all("""SELECT t.id,t.name,t.department_id,t.manager_id FROM teams t JOIN departments d ON d.id=t.department_id
        WHERE t.is_active AND d.is_active ORDER BY lower(t.name),t.id""")


def to_start():
    """People who accepted an offer and whose onboarding nobody has started yet."""
    return fetch_all("""SELECT a.id AS application_id,c.full_name,j.title AS job_title,a.joining_on FROM applications a
        JOIN candidates c ON c.id=a.candidate_id JOIN jobs j ON j.id=a.job_id
        WHERE a.step='accepted' AND a.joined_at IS NULL
        AND NOT EXISTS (SELECT 1 FROM employees e WHERE e.application_id=a.id)
        AND NOT EXISTS (SELECT 1 FROM onboardings o WHERE o.application_id=a.id AND o.status<>'stopped') ORDER BY a.joining_on NULLS LAST,a.id""")


def get(onboarding_id, lock=False):
    return CONTACT.open(fetch_one(f"SELECT {COLUMNS} {FROM} WHERE o.id=%s" + (' FOR UPDATE OF o' if lock else ''), (onboarding_id,)))


def of_application(application_id):
    return fetch_one("""SELECT id,status FROM onboardings
        WHERE application_id=%s ORDER BY (status<>'stopped') DESC,created_at DESC LIMIT 1""", (application_id,))


def of_user(user_id):
    """The onboarding behind the account of somebody who works here."""
    row = fetch_one('SELECT onboarding_id FROM users WHERE id=%s AND NOT is_joining', (user_id,))
    return row and row['onboarding_id']


def of_employee(employee_id):
    row = fetch_one("SELECT id FROM onboardings WHERE employee_id=%s AND status='done'", (employee_id,))
    return row and row['id']


def stand_ins():
    """All of HR with this access, or the super admins when there is nobody."""
    return [row['id'] for row in fetch_all("""WITH able AS (SELECT u.id,u.role FROM users u JOIN user_permissions up ON up.user_id=u.id
            JOIN permissions p ON p.id=up.permission_id WHERE u.is_active AND p.key='onboarding.update' AND u.role IN ('hr','super_admin'))
        SELECT id FROM able WHERE role='hr' OR NOT EXISTS (SELECT 1 FROM able WHERE role='hr') ORDER BY id""")]


def open_for_email(email):
    return fetch_one(f'SELECT id,full_name FROM onboardings WHERE contact_email_hmac=%s AND status IN {OPEN}',
                     (ONBOARDINGS.lookup('contact_email', email),))


def employee_with(personal_email):
    """Somebody who works or worked here and has this personal address."""
    from apps.common.security.fields import EMPLOYEES
    return fetch_one("""SELECT e.id,u.name,u.is_active FROM employees e JOIN users u ON u.id=e.user_id WHERE e.personal_email_hmac=%s
        ORDER BY u.is_active DESC LIMIT 1""", (EMPLOYEES.lookup('personal_email', personal_email),))


def candidate(application_id):
    row = fetch_one("""SELECT c.id,c.full_name,c.email,c.phone,c.email_enc,c.phone_enc,c.email_hmac,j.title AS job_title,j.department_id,
        j.hiring_manager_id,j.hr_owner_id,a.joining_on,a.step,a.joined_at
        FROM applications a JOIN candidates c ON c.id=a.candidate_id JOIN jobs j ON j.id=a.job_id WHERE a.id=%s FOR UPDATE OF a""", (application_id,))
    return CANDIDATES.open(row)


def create(values):
    onboarding_id = uuid4()
    sealed = ONBOARDINGS.seal(onboarding_id, {'contact_email': values['contact_email']})
    row = {**{key: value for key, value in values.items() if key != 'contact_email'}, **sealed, 'id': onboarding_id}
    execute(f"INSERT INTO onboardings ({','.join(row)}) VALUES ({','.join(['%s'] * len(row))})", tuple(row.values()))
    return onboarding_id


def set_contact_email(onboarding_id, email):
    sealed = CONTACT.seal(onboarding_id, {'contact_email': email})
    update(onboarding_id, **sealed)


def update(onboarding_id, **values):
    """Keys come from this app only, never from a request."""
    execute(f"UPDATE onboardings SET {','.join(f'{key}=%s' for key in values)} WHERE id=%s", (*values.values(), onboarding_id))


def move_joining(application_id, joining_on):
    execute('UPDATE applications SET joining_on=%s,updated_at=now() WHERE id=%s', (joining_on, application_id))


def count_as_joined(application_id, latest):
    """The candidate has joined, when their joining date is `latest` or earlier. True when this recorded it."""
    return bool(execute('''UPDATE applications SET joined_at=now(),updated_at=now()
        WHERE id=%s AND step='accepted' AND joined_at IS NULL AND joining_on<=%s''', (application_id, latest)))


def due_to_join(before):
    """Verified candidates whose joining date was before this day, and who are not recorded as joined yet."""
    return fetch_all('''SELECT o.id, o.application_id FROM onboardings o JOIN applications a ON a.id=o.application_id
        WHERE o.status='done' AND a.step='accepted' AND a.joined_at IS NULL AND a.joining_on<%s ORDER BY o.id''', (before,))


# ---------- answers ----------
def copy_forms(onboarding_id, forms, values):
    """The forms of this person as they are now. What the ATS knows already is filled in."""
    asked, place = set(), 0
    for form in forms:
        for question in form['questions']:
            # Two forms may both ask for the phone number. The new joiner is asked once.
            if question['fills'] in asked:
                continue
            asked |= {question['fills']} - {None}
            place += 10
            answer_id = uuid4()
            sealed = ONBOARDING_ANSWERS.seal(answer_id, {'value': values.get(question['fills'])})
            row = {**{key: question[key] for key in ('fills', 'label', 'help', 'kind', 'is_required', 'may_come_later', 'max_files')},
                   'id': answer_id, 'onboarding_id': onboarding_id, 'question_id': question['id'], 'form_name': form['name'],
                   'choices': json.dumps(question['choices']), 'position': place, 'value_enc': sealed['value_enc']}
            execute(f"INSERT INTO onboarding_answers ({','.join(row)}) VALUES ({','.join(['%s'] * len(row))})", tuple(row.values()))


def _answer(row):
    row = ONBOARDING_ANSWERS.open(row)
    if row is not None:
        row['choices'] = json.loads(row['choices']) if isinstance(row['choices'], str) else row['choices']
    return row


def answers(onboarding_id):
    rows = [_answer(row) for row in fetch_all(f"""SELECT {ANSWER},u.name AS checked_by_name FROM onboarding_answers x
        LEFT JOIN users u ON u.id=x.checked_by WHERE x.onboarding_id=%s ORDER BY x.position,x.id""", (onboarding_id,))]
    files = {}
    for file in fetch_all("""SELECT id,answer_id,file_name,mime_type,size_bytes,uploaded_at FROM onboarding_files
            WHERE onboarding_id=%s AND removed_at IS NULL ORDER BY uploaded_at,id""", (onboarding_id,)):
        files.setdefault(file['answer_id'], []).append(file)
    return [{**row, 'files': files.get(row['id'], [])} for row in rows]


def answer(onboarding_id, answer_id):
    return _answer(fetch_one(f'SELECT {ANSWER} FROM onboarding_answers x WHERE x.onboarding_id=%s AND x.id=%s FOR UPDATE', (onboarding_id, answer_id)))


def set_answer(answer_id, value, later_on=None):
    execute('UPDATE onboarding_answers SET value_enc=%s,later_on=%s,changed_at=clock_timestamp() WHERE id=%s',
            (ONBOARDING_ANSWERS.seal(answer_id, {'value': value})['value_enc'], later_on, answer_id))


def touch_answer(answer_id):
    execute('UPDATE onboarding_answers SET later_on=NULL,changed_at=clock_timestamp() WHERE id=%s', (answer_id,))


def check(answer_ids, state, reason, actor_id):
    execute('UPDATE onboarding_answers SET state=%s,reason=%s,checked_by=%s,checked_at=clock_timestamp() WHERE id=ANY(%s)',
            (state, reason, actor_id, answer_ids))


def reopen(answer_id):
    execute("UPDATE onboarding_answers SET state='open',reason=NULL WHERE id=%s", (answer_id,))


def reopen_corrected(onboarding_id):
    execute("UPDATE onboarding_answers SET state='open',reason=NULL WHERE onboarding_id=%s AND state='again'", (onboarding_id,))


def clear_answers(onboarding_id):
    execute('UPDATE onboarding_answers SET value_enc=NULL WHERE onboarding_id=%s', (onboarding_id,))


# ---------- the login ----------
def earlier_login(company_email, contact_email):
    """The closed login of the same person, whose onboarding was stopped before they had any access."""
    return fetch_one("""SELECT u.id FROM users u JOIN onboardings o ON o.id=u.onboarding_id WHERE lower(u.email)=%s AND u.is_joining
        AND NOT u.is_active AND o.status='stopped' AND o.contact_email_hmac=%s FOR UPDATE OF u""",
        (company_email, ONBOARDINGS.lookup('contact_email', contact_email)))


def link_login(user_id, onboarding_id, name):
    execute('UPDATE users SET onboarding_id=%s,is_joining=true,is_active=true,name=%s WHERE id=%s', (onboarding_id, name, user_id))


def open_intranet(user_id):
    execute('UPDATE users SET is_joining=false WHERE id=%s', (user_id,))


def close_login(user_id):
    execute('UPDATE users SET is_active=false WHERE id=%s', (user_id,))


# ---------- link ----------
def link(onboarding_id):
    return CONTACT.open(fetch_one("""SELECT id,is_practice,status,full_name,contact_email_enc,contact_email_hmac,link_version,link_until
        FROM onboardings WHERE id=%s FOR UPDATE""", (onboarding_id,)))


# ---------- accounts ----------
def claim():
    """The next person whose accounts have to be made, for five minutes. After a crash they are due again."""
    row = fetch_one("""UPDATE onboardings SET attempts=attempts+1,lease_until=clock_timestamp()+interval '5 minutes'
        WHERE id=(SELECT id FROM onboardings WHERE status='creating' AND NOT is_practice AND next_attempt_at<=clock_timestamp()
            AND (lease_until IS NULL OR lease_until<clock_timestamp()) ORDER BY next_attempt_at,id LIMIT 1 FOR UPDATE SKIP LOCKED)
        RETURNING id""")
    return row and get(row['id'])


def wait(onboarding_id, minutes, problem):
    execute("""UPDATE onboardings SET lease_until=NULL,problem=%s,next_attempt_at=clock_timestamp()+make_interval(mins=>%s)
        WHERE id=%s AND status='creating'""", (problem, minutes, onboarding_id))


def google_accounts_today():
    return fetch_one("SELECT COUNT(*) AS n FROM onboardings WHERE google_id IS NOT NULL AND google_made_at>now()-interval '1 day'")['n']


def google_to_close():
    return fetch_all("""SELECT id,google_id FROM onboardings WHERE status='stopped' AND google_id IS NOT NULL AND google_closed_at IS NULL
        ORDER BY stopped_at LIMIT 50""")


def first_password(onboarding_id):
    row = fetch_one('SELECT id,first_password_enc,first_password_until FROM onboardings WHERE id=%s FOR UPDATE', (onboarding_id,))
    return replace(ONBOARDINGS, columns={'first_password': str}, indexes={}).open(row)


def set_first_password(onboarding_id, password, until):
    sealed = ONBOARDINGS.seal(onboarding_id, {'first_password': password})
    update(onboarding_id, first_password_enc=sealed['first_password_enc'], first_password_until=until)


def forget_old_passwords():
    return execute('UPDATE onboardings SET first_password_enc=NULL WHERE first_password_enc IS NOT NULL AND first_password_until<now()')


def address_is_used(email, *, contact_email=None, onboarding_id=None):
    """By an account, of former employees too, or planned for another new joiner."""
    if contact_email and earlier_login(email, contact_email):
        return False
    return fetch_one("""SELECT EXISTS (SELECT 1 FROM users WHERE lower(email)=%(email)s AND (onboarding_id IS NULL OR onboarding_id IS DISTINCT FROM %(own)s))
        OR EXISTS (SELECT 1 FROM onboardings WHERE company_email=%(email)s AND id IS DISTINCT FROM %(own)s AND status<>'stopped') AS used""",
        {'email': email, 'own': onboarding_id})['used']


# ---------- emails ----------
def pending_documents(today, practice, onboarding_id=None):
    """What somebody who works here still owes, one row a person: required and promised documents without a file, and those
    HR asked for again. A promised one counts from its day."""
    return fetch_all("""SELECT o.id,u.id AS user_id,array_agg(x.label ORDER BY x.position,x.id) AS labels
        FROM onboarding_answers x JOIN onboardings o ON o.id=x.onboarding_id JOIN users u ON u.onboarding_id=o.id
        WHERE o.status='done' AND o.is_practice=%s AND u.is_active AND x.kind='file' AND (%s::uuid IS NULL OR o.id=%s)
            AND (x.state='again' OR ((x.is_required OR x.later_on IS NOT NULL) AND COALESCE(x.later_on<=%s,true)
                AND NOT EXISTS (SELECT 1 FROM onboarding_files f WHERE f.answer_id=x.id AND f.removed_at IS NULL)))
        GROUP BY o.id,u.id ORDER BY o.id""", (practice, onboarding_id, onboarding_id, today))


def to_remind(today):
    return [row['id'] for row in fetch_all("""SELECT id FROM onboardings WHERE status IN ('sent','sent_back') AND NOT is_practice AND reminders<5
        AND (reminded_on IS NULL OR reminded_on<%s) AND (due_on IN (%s+3,%s) OR (due_on<%s AND (%s-due_on)%%3=0)) ORDER BY id""",
        (today,) * 5)]

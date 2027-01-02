"""The form templates and their questions."""
import json

from apps.common.db.queries import execute, fetch_all, fetch_one

FIELDS = ('label', 'help', 'kind', 'is_required', 'may_come_later', 'max_files')


def active(form_ids=None):
    """All templates, or the given ones, with their questions. The oldest comes first."""
    forms = fetch_all("""SELECT id,name,is_default FROM onboarding_forms
        WHERE is_active AND (%(ids)s::uuid[] IS NULL OR id=ANY(%(ids)s::uuid[])) ORDER BY created_at,id""", {'ids': form_ids})
    questions = {}
    for row in fetch_all(f"""SELECT id,form_id,fills,choices,{','.join(FIELDS)} FROM onboarding_questions
            WHERE is_active AND form_id=ANY(%s) ORDER BY position,id""", ([form['id'] for form in forms],)):
        row['choices'] = json.loads(row['choices']) if isinstance(row['choices'], str) else row['choices']
        questions.setdefault(row.pop('form_id'), []).append(row)
    return [{**form, 'questions': questions.get(form['id'], [])} for form in forms]


def get(form_id):
    """One template, locked for a change."""
    fetch_one('SELECT id FROM onboarding_forms WHERE id=%s FOR UPDATE', (form_id,))
    return next(iter(active([form_id])), None)


def name_is_used(name, form_id):
    return fetch_one('SELECT EXISTS (SELECT 1 FROM onboarding_forms WHERE is_active AND lower(name)=lower(%s) AND id IS DISTINCT FROM %s) AS used',
                     (name, form_id))['used']


def create(name, is_default, actor_id, is_active=True):
    return fetch_one('INSERT INTO onboarding_forms (name,is_default,is_active,updated_by) VALUES (%s,%s,%s,%s) RETURNING id',
                     (name, is_default, is_active, actor_id))['id']


def update(form_id, name, is_default, actor_id):
    execute('UPDATE onboarding_forms SET name=%s,is_default=%s,updated_by=%s,updated_at=now() WHERE id=%s', (name, is_default, actor_id, form_id))


def retire(form_id, actor_id):
    execute('UPDATE onboarding_forms SET is_active=false,updated_by=%s,updated_at=now() WHERE id=%s', (actor_id, form_id))


def save_question(form_id, row, position, actor_id):
    """Returns the id."""
    names = ('fills', *FIELDS, 'choices', 'position', 'updated_by')
    values = (row['fills'], *(row[field] for field in FIELDS), json.dumps(row['choices']), position, actor_id)
    if row['id'] is None:
        return fetch_one(f"INSERT INTO onboarding_questions (form_id,{','.join(names)}) VALUES (%s,{','.join(['%s'] * len(names))}) RETURNING id",
                         (form_id, *values))['id']
    execute(f"UPDATE onboarding_questions SET {','.join(f'{name}=%s' for name in names)},updated_at=now() WHERE id=%s", (*values, row['id']))
    return row['id']


def free_fields(question_ids):
    execute('UPDATE onboarding_questions SET fills=NULL WHERE id=ANY(%s)', (question_ids,))


def retire_questions(question_ids, actor_id):
    execute('UPDATE onboarding_questions SET is_active=false,updated_by=%s,updated_at=now() WHERE id=ANY(%s)', (actor_id, question_ids))

import json

from apps.common.db.queries import execute, fetch_all

FIELDS = ('section', 'label', 'help', 'kind', 'is_required', 'audience', 'may_come_later', 'max_files')


def active():
    rows = fetch_all(f"SELECT id,fills,choices,{','.join(FIELDS)} FROM onboarding_questions WHERE is_active ORDER BY position,id")
    return [{**row, 'choices': json.loads(row['choices']) if isinstance(row['choices'], str) else row['choices']} for row in rows]


def save(row, position, actor_id):
    values = (*(row[field] for field in FIELDS), json.dumps(row['choices']), position, actor_id)
    names = (*FIELDS, 'choices', 'position', 'updated_by')
    if row['id'] is None:
        execute(f"INSERT INTO onboarding_questions ({','.join(names)}) VALUES ({','.join(['%s'] * len(names))})", values)
    else:
        execute(f"UPDATE onboarding_questions SET {','.join(f'{name}=%s' for name in names)},updated_at=now() WHERE id=%s", (*values, row['id']))


def retire(question_ids, actor_id):
    execute('UPDATE onboarding_questions SET is_active=false,updated_by=%s,updated_at=now() WHERE id=ANY(%s)', (actor_id, question_ids))

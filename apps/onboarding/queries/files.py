"""What the database knows about each file. The file itself is in integrations/storage.py."""
from apps.common.db.queries import execute, fetch_all, fetch_one


def add(*, file_id, onboarding_id, answer_id, storage_key, file_name, mime_type, size_bytes, sha256):
    return fetch_one("""INSERT INTO onboarding_files (id,onboarding_id,answer_id,storage_key,file_name,mime_type,size_bytes,content_sha256)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id,answer_id,file_name,mime_type,size_bytes,uploaded_at""",
        (file_id, onboarding_id, answer_id, storage_key, file_name, mime_type, size_bytes, sha256))


def get(file_id):
    return fetch_one('SELECT * FROM onboarding_files WHERE id=%s AND removed_at IS NULL', (file_id,))


def count(answer_id):
    return fetch_one('SELECT COUNT(*) AS n FROM onboarding_files WHERE answer_id=%s AND removed_at IS NULL', (answer_id,))['n']


def count_ever(onboarding_id):
    """Removed ones too, so that nobody can fill the storage by replacing files again and again."""
    return fetch_one('SELECT COUNT(*) AS n FROM onboarding_files WHERE onboarding_id=%s', (onboarding_id,))['n']


def remove(onboarding_id, answer_id, file_id):
    return fetch_one("""UPDATE onboarding_files SET removed_at=now() WHERE onboarding_id=%s AND answer_id=%s AND id=%s AND removed_at IS NULL
        RETURNING answer_id""", (onboarding_id, answer_id, file_id))


def remove_all(onboarding_id):
    execute('UPDATE onboarding_files SET removed_at=now() WHERE onboarding_id=%s AND removed_at IS NULL', (onboarding_id,))


def removed(before):
    return fetch_all('SELECT id,storage_key FROM onboarding_files WHERE removed_at<%s ORDER BY removed_at LIMIT 500', (before,))


def forget(file_id):
    execute('DELETE FROM onboarding_files WHERE id=%s', (file_id,))


def known(keys):
    return {row['storage_key'] for row in fetch_all('SELECT storage_key FROM onboarding_files WHERE storage_key=ANY(%s)', (keys,))}


def to_clear(before):
    """People who did not join, once their documents were kept long enough."""
    return [row['id'] for row in fetch_all("""SELECT id FROM onboardings WHERE stopped_at<%s AND cleared_at IS NULL ORDER BY id""", (before,))]


def described(file_id):
    """What a download is named after: the person, the question, and which of its files this one is."""
    return fetch_one('''SELECT o.full_name, a.label, f.mime_type,
        (SELECT COUNT(*) FROM onboarding_files x WHERE x.answer_id=f.answer_id AND x.removed_at IS NULL
            AND (x.uploaded_at, x.id) <= (f.uploaded_at, f.id)) AS number
        FROM onboarding_files f JOIN onboarding_answers a ON a.id=f.answer_id JOIN onboardings o ON o.id=f.onboarding_id
        WHERE f.id=%s''', (file_id,))

"""Encrypt rows written before encryption existed, and move rows to the newest key.

Safe to stop and restart: each batch commits separately and finished rows no longer match.
"""
import hashlib

from django.db import transaction

from apps.common.db.queries import execute, fetch_all, fetch_one

from . import crypto
from .fields import TABLES

BATCH = 200
FILE_BATCH = 10
FIRST_ID = '00000000-0000-0000-0000-000000000000'


def _plain(spec):
    return tuple(spec.columns) if spec.once_plain else ()


def _outdated(spec):
    plain = [f'{column} IS NOT NULL' for column in _plain(spec)]
    old_key = [f"split_part({column}_enc, ':', 1) <> %s" for column in spec.columns]
    return '(' + ' OR '.join(plain + old_key) + ')', (crypto.active_version(),) * len(spec.columns)


OLD_DOCUMENT = "substring(content_enc FROM 1 FOR %s) <> %s"
OLD_FILE = "(content IS NOT NULL OR substring(content_enc FROM 1 FOR %s) <> %s)"


def _file_params():
    prefix = crypto.active_version().encode() + b':'
    return len(prefix), prefix


def pending():
    """Count rows that are still plaintext or use an older key."""
    counts = {}
    for spec in TABLES:
        where, params = _outdated(spec)
        counts[spec.table] = fetch_one(f'SELECT COUNT(*) AS n FROM {spec.table} WHERE {where}', params)['n']
    counts['resume_contents'] = fetch_one(f'SELECT COUNT(*) AS n FROM resume_contents WHERE {OLD_FILE}', _file_params())['n']
    counts['leave_documents'] = fetch_one(f'SELECT COUNT(*) AS n FROM leave_documents WHERE {OLD_DOCUMENT}', _file_params())['n']
    return counts


def _seal_batch(spec, after, rebuild_index):
    where, params = _outdated(spec)
    columns = ', '.join(('id', *_plain(spec), *spec.stored))
    rows = fetch_all(f'SELECT {columns} FROM {spec.table} WHERE id > %s AND ({where} OR %s) ORDER BY id LIMIT %s FOR UPDATE',
                     (after, *params, rebuild_index, BATCH))
    for row in rows:
        values = spec.open(row)
        sealed = spec.seal(row['id'], values)
        # Prove the new copy is readable before the original is cleared.
        check = spec.open({'id': row['id'], **dict.fromkeys(_plain(spec)), **sealed})
        if any(check[column] != values[column] for column in spec.columns):
            raise RuntimeError(f"Encrypted copy does not match for {spec.table} row {row['id']}")
        assignments = [f'{column}=%s' for column in sealed] + [f'{column}=NULL' for column in _plain(spec)]
        execute(f"UPDATE {spec.table} SET {', '.join(assignments)} WHERE id=%s", (*sealed.values(), row['id']))
    return rows


def _file_batch(after):
    rows = fetch_all(f"""SELECT rc.resume_id AS id, rc.content, rc.content_enc, r.content_sha256
        FROM resume_contents rc JOIN resumes r ON r.id=rc.resume_id
        WHERE rc.resume_id > %s AND {OLD_FILE} ORDER BY rc.resume_id LIMIT %s FOR UPDATE OF rc""",
        (after, *_file_params(), FILE_BATCH))
    for row in rows:
        content = file_content(row)
        execute('UPDATE resume_contents SET content=NULL, content_enc=%s WHERE resume_id=%s',
                (crypto.encrypt_bytes(content, table='resume_contents', column='content', row_id=row['id']), row['id']))
    return rows


def _document_batch(after):
    """Leave documents were always encrypted, so only an older key matters here."""
    rows = fetch_all(f"""SELECT id, content_enc, content_sha256 FROM leave_documents
        WHERE id > %s AND {OLD_DOCUMENT} ORDER BY id LIMIT %s FOR UPDATE""", (after, *_file_params(), FILE_BATCH))
    for row in rows:
        content = document_content(row)
        execute('UPDATE leave_documents SET content_enc=%s WHERE id=%s',
                (crypto.encrypt_bytes(content, table='leave_documents', column='content', row_id=row['id']), row['id']))
    return rows


def document_content(row):
    content = crypto.decrypt_bytes(row['content_enc'], table='leave_documents', column='content', row_id=row['id'])
    if hashlib.sha256(content).hexdigest() != row['content_sha256']:
        raise RuntimeError(f"Leave document {row['id']} does not match its stored SHA-256")
    return content


def file_content(row):
    content = bytes(row['content']) if row['content_enc'] is None else crypto.decrypt_bytes(
        row['content_enc'], table='resume_contents', column='content', row_id=row['id'])
    if hashlib.sha256(content).hexdigest() != row['content_sha256']:
        raise RuntimeError(f"Resume {row['id']} does not match its stored SHA-256")
    return content


def _batches(load):
    done, after = 0, FIRST_ID
    while True:
        with transaction.atomic():
            rows = load(after)
        if not rows:
            return done
        done, after = done + len(rows), rows[-1]['id']


def encrypt_all(rebuild_index=False):
    counts = {spec.table: _batches(lambda after, spec=spec: _seal_batch(spec, after, rebuild_index)) for spec in TABLES}
    return {**counts, 'resume_contents': _batches(_file_batch), 'leave_documents': _batches(_document_batch)}


def verify_all():
    """Decrypt every value and recompute every lookup hash and file hash. Raises on the first problem."""
    counts = {}
    for spec in TABLES:
        def load(after, spec=spec):
            columns = ', '.join(('id', *_plain(spec), *spec.stored))
            rows = fetch_all(f'SELECT {columns} FROM {spec.table} WHERE id > %s ORDER BY id LIMIT %s', (after, BATCH))
            for row in rows:
                stored = {index: row[index] for index in spec.indexes.values()}
                values = spec.open(row)
                for column, index in spec.indexes.items():
                    expected = None if values[column] is None else spec.lookup(column, values[column])
                    if stored[index] != expected:
                        raise RuntimeError(f"Lookup hash is wrong for {spec.table} row {row['id']}")
            return rows
        counts[spec.table] = _batches(load)

    def load_files(after):
        rows = fetch_all("""SELECT rc.resume_id AS id, rc.content, rc.content_enc, r.content_sha256
            FROM resume_contents rc JOIN resumes r ON r.id=rc.resume_id
            WHERE rc.resume_id > %s ORDER BY rc.resume_id LIMIT %s""", (after, FILE_BATCH))
        for row in rows:
            file_content(row)
        return rows

    def load_documents(after):
        rows = fetch_all('SELECT id, content_enc, content_sha256 FROM leave_documents WHERE id > %s ORDER BY id LIMIT %s',
                         (after, FILE_BATCH))
        for row in rows:
            document_content(row)
        return rows
    return {**counts, 'resume_contents': _batches(load_files), 'leave_documents': _batches(load_documents)}

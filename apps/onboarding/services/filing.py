"""Save and open one uploaded document, before and after somebody starts working here."""
import hashlib
from uuid import uuid4

from ninja.errors import HttpError

from apps.common.db.rls import onboarding_context
from apps.common.security import crypto
from apps.common.services.files import check_unchanged
from apps.hrms.services.documents import inspect_document
from apps.onboarding.integrations import storage
from apps.onboarding.queries import files, onboardings as queries
from apps.recruitment.integrations.http import ProviderError

MAX_FILES = 60


def check_room(onboarding_id, row):
    if row['kind'] != 'file':
        raise HttpError(400, 'This question has no file')
    if files.count(row['id']) >= row['max_files']:
        raise HttpError(409, 'Remove a file first')
    if files.count_ever(onboarding_id) >= MAX_FILES:
        raise HttpError(409, 'Too many files were uploaded. Please write to your contact at Pravi')


def save(onboarding_id, file, *, allowed, saved):
    """Encrypt first, then S3, then the database. A file without a record is found and deleted by the nightly job.

    allowed returns the locked answer or refuses, and saved makes the response. Both run inside the context of this person.
    """
    name, mime_type, content = inspect_document(file)
    with onboarding_context(onboarding_id):
        check_room(onboarding_id, allowed())
    file_id, key = uuid4(), storage.new_key()
    sealed = crypto.encrypt_bytes(content, table='onboarding_files', column='content', row_id=file_id)
    # In its own transaction, so that a slow answer of S3 never keeps the forms locked.
    with onboarding_context(onboarding_id):
        try:
            storage.save(key, sealed)
        except ProviderError as exc:
            raise HttpError(503, 'The file could not be saved. Please try again') from exc
    with onboarding_context(onboarding_id):
        row = allowed()
        check_room(onboarding_id, row)
        files.add(file_id=file_id, onboarding_id=onboarding_id, answer_id=row['id'], storage_key=key, file_name=name, mime_type=mime_type,
                  size_bytes=len(content), sha256=hashlib.sha256(content).hexdigest())
        queries.touch_answer(row['id'])
        return saved()


def read(file):
    """The decrypted content. Callers check who asks, and record it."""
    try:
        content = crypto.decrypt_bytes(storage.read(file['storage_key']), table='onboarding_files', column='content', row_id=file['id'])
    except ProviderError as exc:
        raise HttpError(503, 'The file cannot be opened right now. Please try again') from exc
    check_unchanged(content, file['content_sha256'], f"Onboarding file {file['id']}")
    return content

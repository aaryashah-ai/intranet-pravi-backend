"""The documents of somebody who works here: their own under My profile, and the list for HR on the person page.

What was promised for later is uploaded here, and HR checks it on the page of the new joiner.
"""
from ninja.errors import HttpError

from apps.common.db.rls import onboarding_context
from apps.common.services.audit import audited_transaction
from apps.onboarding.configuration import is_on, require_on
from apps.onboarding.queries import files, onboardings as queries
from apps.onboarding.services import emails, filing
from apps.onboarding.services.common import allowed, audit
from apps.onboarding.services.names import download_name
from apps.people.services.common import found, today

FIELDS = ('id', 'label', 'help', 'is_required', 'max_files', 'later_on', 'state', 'reason', 'files')


def is_open(row):
    """What HR accepted stays as it is, except when the file itself was only promised."""
    return row['state'] != 'ok' or not row['files']


def listed(onboarding_id):
    return [{**{key: row[key] for key in FIELDS}, 'can_change': is_open(row)} for row in queries.answers(onboarding_id)
            if row['kind'] == 'file' and (row['is_required'] or row['files'] or row['later_on'])]


# ---------- their own ----------
def own(user):
    onboarding_id = queries.of_user(user.id) if is_on() else None
    if onboarding_id is None:
        return []
    with onboarding_context(onboarding_id):
        return listed(onboarding_id) if queries.get(onboarding_id)['status'] == 'done' else []


def mine(user):
    require_on()
    return found(queries.of_user(user.id), 'Document')


def changeable(onboarding_id, answer_id):
    if queries.get(onboarding_id, lock=True)['status'] != 'done':
        raise HttpError(409, 'Your documents cannot be changed')
    row = found(queries.answer(onboarding_id, answer_id), 'Document')
    if row['state'] == 'ok' and files.count(answer_id):
        raise HttpError(409, 'HR already accepted this document')
    return row


def upload(user, answer_id, file):
    onboarding_id = mine(user)

    def saved():
        queries.reopen(answer_id)
        row = next(row for row in listed(onboarding_id) if row['id'] == answer_id)
        # Several files of one document on one day are one message.
        person = queries.get(onboarding_id)
        emails.tell_hr(person, f"{person['full_name']} uploaded a document: {row['label']}", f'document:{answer_id}:{today()}')
        return row
    return filing.save(onboarding_id, file, allowed=lambda: changeable(onboarding_id, answer_id), saved=saved)


def remove_file(user, answer_id, file_id):
    onboarding_id = mine(user)
    with onboarding_context(onboarding_id):
        changeable(onboarding_id, answer_id)
        if files.remove(onboarding_id, answer_id, file_id) is None:
            raise HttpError(404, 'File not found')
        return listed(onboarding_id)


@audited_transaction
def open_own(user, file_id):
    onboarding_id = mine(user)
    with onboarding_context(onboarding_id):
        file = files.get(file_id)
        if file is None or file['onboarding_id'] != onboarding_id or queries.get(onboarding_id)['status'] != 'done':
            raise HttpError(404, 'File not found')
        content = filing.read(file)
        audit(user.id, 'file_opened', onboarding_id, file_id=file_id)
        named = files.described(file_id)
    return {**file, 'content': content, 'file_name': download_name(named['full_name'], named)}


# ---------- for HR ----------
def of_employee(actor, employee_id):
    allowed(actor)
    onboarding_id = queries.of_employee(employee_id)
    if onboarding_id is None:
        return {'onboarding_id': None, 'documents': [], 'answers': []}
    # What has a field of its own is in the employee record already.
    answers = [row for row in queries.answers(onboarding_id) if row['value'] and not row['fills']]
    return {'onboarding_id': onboarding_id, 'documents': listed(onboarding_id), 'answers': answers}

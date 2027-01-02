"""What a new joiner does after signing in: fill in the forms, send them, wait for HR."""
import re
from datetime import date, timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from ninja.errors import HttpError

from apps.common.phone import WRONG as WRONG_PHONE, indian_mobile
from apps.common.db.rls import onboarding_context
from apps.common.services.audit import audited_transaction
from apps.onboarding.configuration import practice, require_on
from apps.onboarding.queries import files, onboardings as queries
from apps.onboarding.services import emails, filing
from apps.onboarding.services.common import audit
from apps.onboarding.services.names import download_name
from apps.people.services.common import today

PRACTICE_NOTICE = ('We use these details and documents to prepare your employment. Only HR and super admins can open them. '
                   'If you do not join us, we delete them after 30 days.')


def notice():
    if practice():
        return {'version': 'practice', 'text': PRACTICE_NOTICE}
    return {'version': settings.ONBOARDING_NOTICE_VERSION, 'text': settings.ONBOARDING_NOTICE_TEXT}


def is_answered(row):
    return bool(row['value'] or row['files'] or row['later_on'])


# ---------- read ----------
def forms(user):
    require_on()
    with onboarding_context(user.joining_id):
        person = queries.get(user.joining_id)
        shown = person['status'] in emails.FORM_OPEN
        return {'practice': person['is_practice'], 'status': person['status'], 'full_name': person['full_name'],
                'job_title': person['job_title'], 'joining_on': person['joining_on'], 'due_on': person['due_on'], 'hr_name': person['hr_name'],
                'submitted_at': person['submitted_at'], 'notice': notice(),
                # After they are sent nothing is shown any more, so a forgotten open page gives nothing away.
                'answers': [seen(row, person['status']) for row in queries.answers(user.joining_id)] if shown else []}


def seen(row, status):
    return {**{key: row[key] for key in ('id', 'form', 'fills', 'label', 'help', 'kind', 'choices', 'is_required', 'may_come_later',
                                         'max_files', 'value', 'later_on', 'reason', 'files')},
            'can_change': can_change(row, status), 'is_corrected': is_corrected(row)}


def can_change(row, status):
    return status == 'sent' or (status == 'sent_back' and row['state'] == 'again')


def is_corrected(row):
    return row['state'] != 'again' or (row['changed_at'] is not None and row['changed_at'] > row['checked_at'])


# ---------- change ----------
def clean(row, value):
    """The stored text of an answer, or None when it was emptied."""
    value = re.sub(r'[^\S\n]+', ' ', value.replace('\r\n', '\n')).strip()
    if not value:
        return None
    if row['kind'] == 'date':
        try:
            day = date.fromisoformat(value)
        except ValueError as exc:
            raise HttpError(400, 'Enter a real date, as day, month and year') from exc
        if row['fills'] and day > today():
            raise HttpError(400, f"{row['label']} cannot be in the future")
        if row['fills'] and day <= date(1900, 1, 1):
            raise HttpError(400, f"{row['label']} must be after 1900. Check the year")
        if row['fills'] == 'date_of_birth' and day > today() - timedelta(days=365 * 15):
            raise HttpError(400, 'You must be at least 15 years old. Check the year of your date of birth')
        return day.isoformat()
    if row['kind'] == 'choice' and value not in row['choices']:
        raise HttpError(400, 'Choose one of the options shown')
    if row['kind'] == 'phone':
        if (number := indian_mobile(value)) is None:
            raise HttpError(400, WRONG_PHONE)
        return number
    if row['kind'] != 'long_text' and '\n' in value:
        raise HttpError(400, f"Write {row['label'].lower()} on one line")
    if len(value) > (2000 if row['kind'] == 'long_text' else 200):
        raise HttpError(400, f"{row['label']} can have {2000 if row['kind'] == 'long_text' else 200} characters at most")
    return value


def changeable(user, answer_id):
    require_on()
    status = locked_open(user)['status']
    row = queries.answer(user.joining_id, answer_id)
    if row is None:
        raise HttpError(404, 'Question not found')
    if not can_change(row, status):
        raise HttpError(409, 'This answer was already accepted')
    return row


def locked_open(user):
    person = queries.get(user.joining_id, lock=True)
    if person['status'] not in emails.FORM_OPEN:
        raise HttpError(409, 'The forms were already sent')
    return person


def after_change(user, answer_id):
    status = queries.get(user.joining_id)['status']
    return next(seen(row, status) for row in queries.answers(user.joining_id) if row['id'] == answer_id)


def save(user, answer_id, *, value, later_on):
    with onboarding_context(user.joining_id):
        row = changeable(user, answer_id)
        if row['kind'] == 'file':
            if value is not None:
                raise HttpError(400, 'Upload a file for this question')
            if later_on is not None and not (row['may_come_later'] and later_on > today()):
                raise HttpError(400, 'Choose a day in the future')
            if later_on is not None and files.count(answer_id):
                raise HttpError(409, 'You already uploaded this')
            queries.set_answer(answer_id, None, later_on)
        else:
            queries.set_answer(answer_id, clean(row, value or ''))
        return after_change(user, answer_id)


def upload(user, answer_id, file):
    return filing.save(user.joining_id, file, allowed=lambda: changeable(user, answer_id), saved=lambda: after_change(user, answer_id))


@audited_transaction
def open_file(user, file_id):
    """A new joiner looks at what they uploaded, also while HR is checking it."""
    require_on()
    with onboarding_context(user.joining_id):
        file = files.get(file_id)
        if file is None or file['onboarding_id'] != user.joining_id:
            raise HttpError(404, 'File not found')
        content = filing.read(file)
        audit(user.id, 'file_opened', user.joining_id, file_id=file_id)
        named = files.described(file_id)
    return {**file, 'content': content, 'file_name': download_name(named['full_name'], named)}


def remove_file(user, answer_id, file_id):
    with onboarding_context(user.joining_id):
        changeable(user, answer_id)
        if files.remove(user.joining_id, answer_id, file_id) is None:
            raise HttpError(404, 'File not found')
        return after_change(user, answer_id)


# ---------- send ----------
@audited_transaction
def submit(user, *, notice_version):
    require_on()
    with onboarding_context(user.joining_id):
        person, answers = locked_open(user), queries.answers(user.joining_id)
        if notice_version != notice()['version']:
            raise HttpError(409, 'The notice has changed. Please reload the page')
        # Nobody is held up by a document they do not have yet: it is asked for every day once they work here.
        missing = [row['label'] for row in answers if row['kind'] != 'file' and row['is_required'] and not is_answered(row)]
        missing += [row['label'] for row in answers if row['label'] not in missing and not is_corrected(row)
                    and not (row['kind'] == 'file' and not row['files'])]
        if missing:
            raise HttpError(400, f"Still missing: {', '.join(missing)}")
        born, married = (next((row['value'] for row in answers if row['fills'] == key), None) for key in ('date_of_birth', 'wedding_date'))
        if born and married and married <= born:
            raise HttpError(400, 'The wedding anniversary must be after the date of birth')
        now = timezone.now()
        queries.reopen_corrected(user.joining_id)
        queries.update(user.joining_id, status='to_verify', submitted_at=now, notice_version=notice_version, notice_at=now)
        audit(user.id, 'submitted', user.joining_id)
        what = 'the corrected details' if person['status'] == 'sent_back' else 'their details'
        emails.tell_hr(person, f"{person['full_name']} sent {what} for verification", f'submitted:{now:%Y%m%d%H%M%S%f}')
    return {'status': 'to_verify'}


@transaction.atomic
def clear(onboarding_id):
    """Forget the answers and files of somebody who did not join. The nightly job deletes the files themselves."""
    queries.clear_answers(onboarding_id)
    files.remove_all(onboarding_id)
    queries.update(onboarding_id, cleared_at=timezone.now())

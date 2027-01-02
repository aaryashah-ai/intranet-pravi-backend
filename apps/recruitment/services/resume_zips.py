"""Referred or imported candidates: HR uploads a ZIP of resumes, checks who they are, and then adds them to one job.

Nothing is stored until HR has checked the list. The ZIP is therefore sent twice: once to read it and once to save it.
"""
import hashlib
import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path, PurePosixPath

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.validators import validate_email
from ninja.errors import HttpError

from apps.common import permissions as P
from apps.common.authorization import require_permission
from apps.common.phone import indian_mobile
from apps.common.services.actors import current_actor
from apps.common.services.audit import record_event
from apps.people.queries import employees
from apps.people.services.common import found, today, write_transaction
from apps.recruitment.queries import candidates, intake, jobs, resume_zips as queries
from apps.recruitment.resume_details import read_details
from apps.recruitment.services.commands import once
from apps.recruitment.services.uploads import MAX_BYTES, inspect_resume

MAX_ZIP = 25 * 1024 * 1024
MAX_EXPANDED = 50 * 1024 * 1024
MAX_RESUMES = 50
READING_SECONDS = 20  # The frontend gives up on a request after 30.
READER = Path(__file__).resolve().parents[1] / 'resume_text.py'
# What computers add to a ZIP by themselves.
CLUTTER = {'.ds_store', 'thumbs.db', 'desktop.ini'}
NOTHING = {'full_name': '', 'email': '', 'phone': '', 'city': '', 'experience_years': None, 'notice_period_days': None,
           'class_10': '', 'class_12': '', 'degree': '', 'masters': '', 'skills': []}


def open_zip(upload):
    content = upload.read(MAX_ZIP + 1)
    if not content or len(content) > MAX_ZIP:
        raise HttpError(400, 'The ZIP file must be smaller than 25 MB')
    try:
        archive = zipfile.ZipFile(io.BytesIO(content))
    except (zipfile.BadZipFile, ValueError, OSError) as exc:
        raise HttpError(400, 'This is not a ZIP file, or it is damaged') from exc
    members = [(position, member) for position, member in enumerate(archive.infolist()) if is_document(member)]
    if not members:
        raise HttpError(400, 'There are no files in this ZIP')
    if len(members) > MAX_RESUMES:
        raise HttpError(400, f'Upload at most {MAX_RESUMES} resumes at once. This ZIP has {len(members)}')
    if any(member.flag_bits & 1 for _, member in members):
        raise HttpError(400, 'This ZIP has a password. Make one without a password')
    if sum(member.file_size for _, member in members) > MAX_EXPANDED:
        raise HttpError(400, 'The resumes in this ZIP are larger than 50 MB together')
    names = [member.filename for _, member in members]
    if len(set(names)) != len(names):
        raise HttpError(400, 'Two files in this ZIP have the same name')
    return content, archive, members


def is_document(member):
    path = PurePosixPath(member.filename)
    return bool(path.name) and not (member.is_dir() or path.parts[0] == '__MACOSX' or path.name.startswith('.') or path.name.lower() in CLUTTER)


def resume_in(archive, member):
    """The checked resume. The size in a ZIP can be a lie, so never read more than a resume may have."""
    try:
        with archive.open(member) as file:
            content = file.read(MAX_BYTES + 1)
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, OSError, EOFError, ValueError) as exc:
        raise HttpError(400, 'This file is damaged') from exc
    return inspect_resume(SimpleUploadedFile(PurePosixPath(member.filename).name, content))


def read_texts(content, positions):
    """Position and text of each resume that could be read in time."""
    if not positions:
        return {}
    try:
        output = subprocess.run([sys.executable, '-I', str(READER), *map(str, positions)], input=content,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=READING_SECONDS, check=False).stdout
    except subprocess.TimeoutExpired as exc:
        output = exc.stdout or b''
    texts = {}
    for line in output.splitlines():
        try:
            position, text = json.loads(line)
        except ValueError:  # The last line, when the time was up while it was written.
            continue
        texts[position] = text
    return texts


def read_zip(actor, job_id, upload):
    """What the resumes seem to say. Saves nothing."""
    require_permission(actor, P.CANDIDATES_CREATE)
    found(jobs.get(job_id), 'Job')
    content, archive, members = open_zip(upload)
    problems = {}
    for position, member in members:
        try:
            resume_in(archive, member)
        except HttpError as exc:
            problems[position] = exc.message
    texts = read_texts(content, [position for position, _ in members if position not in problems])
    day, rows = today(), []
    for position, member in members:
        text = texts.get(position, '')
        details = NOTHING if position in problems else read_details(text, member.filename, day, settings.GOOGLE_ALLOWED_DOMAINS)
        # A number from abroad cannot be saved, so it is left for HR to type.
        details = {**details, 'phone': indian_mobile(details['phone']) or ''}
        rows.append({
            'file': member.filename, **details, 'problem': problems.get(position), 'was_read': bool(text.strip()),
            'already_applied': bool(details['email']) and queries.has_applied(details['email'], job_id),
        })
    return {'resumes': rows}


def add_people(actor, job_id, request_id, channel, people, upload):
    """Add the people HR has checked, each with their resume. All of them, or nobody."""
    require_permission(actor, P.CANDIDATES_CREATE)
    if channel != 'referral' and any(person.referred_by for person in people):
        raise HttpError(400, 'Only referred candidates have someone who referred them')
    content, archive, members = open_zip(upload)
    files = {member.filename: member for _, member in members}
    if len({person.file for person in people}) != len(people):
        raise HttpError(400, 'A resume must appear exactly once')
    emails = [person.email.lower() for person in people]
    for person in people:
        if person.file not in files:
            raise HttpError(400, 'The list belongs to another ZIP file. Upload it again')
        try:
            validate_email(person.email)
        except ValidationError as exc:
            raise HttpError(400, f'Check the email of {person.full_name}') from exc
        if person.phone:
            if (number := indian_mobile(person.phone)) is None:
                raise HttpError(400, f'Check the phone number of {person.full_name}')
            person.phone = number
        if emails.count(person.email.lower()) > 1:
            raise HttpError(400, f'Two people have the email {person.email.lower()}')
    resumes = {}
    for person in people:
        try:
            resumes[person.file] = resume_in(archive, files[person.file])
        except HttpError as exc:
            raise HttpError(400, f'{PurePosixPath(person.file).name}: {exc.message}') from exc
    return persist(actor, job_id, request_id, channel, people, resumes, hashlib.sha256(content).hexdigest())


@write_transaction
def persist(actor, job_id, request_id, channel, people, resumes, digest):
    actor = current_actor(actor)
    require_permission(actor, P.CANDIDATES_CREATE)
    found(jobs.get(job_id), 'Job')

    def run():
        day = today()
        for employee_id in {person.referred_by for person in people} - {None}:
            if employees.active_employee(employee_id, day) is None:
                raise HttpError(400, 'Choose someone who works here as the person who referred them')
        try:
            delete_after = day.replace(year=day.year + 3)
        except ValueError:
            delete_after = day.replace(year=day.year + 3, day=28)
        added, already = 0, []
        for person in people:
            values = {**person.model_dump(exclude={'file', 'referred_by'}), 'email': person.email.lower()}
            # Someone who is known from another job keeps the details they gave themselves.
            candidate = candidates.create(values, delete_after) or candidates.find(values['email'])
            application_id = queries.insert_application(candidate['id'], job_id, channel, person.referred_by, actor.id)
            if application_id is None:
                already.append(person.file)
                continue
            intake.save_resume(application_id, *resumes[person.file])
            record_event(actor_id=actor.id, action='applications.referred' if channel == 'referral' else 'applications.imported', entity='applications', entity_id=application_id,
                         old_value={}, new_value={'job_id': str(job_id), 'step': 'applied', 'channel': channel,
                                                  'referred_by': str(person.referred_by) if person.referred_by else None})
            added += 1
        return {'added': added, 'already_applied': already}
    # File names can hold a person's name, so the stored result has only their positions in the list.
    def stored():
        result = run()
        return {**result, 'already_applied': [index for index, person in enumerate(people) if person.file in result['already_applied']]}
    payload = {'job_id': str(job_id), 'channel': channel, 'digest': digest, 'people': [person.model_dump() for person in people]}
    result = once(actor, 'resume_zip', request_id, payload, stored)
    return {**result, 'already_applied': [people[index].full_name for index in result['already_applied']]}

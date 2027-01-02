"""What HR does: start, check, send back, verify, stop."""
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.utils import timezone
from ninja.errors import HttpError

from apps.common import permissions as P
from apps.common.authorization import has_permission, require_permission
from apps.common.phone import indian_mobile
from apps.common.queries.messaging import notify
from apps.common.services.accounts import apply_role_access, require_account_manager
from apps.common.services.audit import audited_transaction
from apps.onboarding.configuration import live, practice
from apps.onboarding.integrations import google_directory
from apps.onboarding.queries import files, onboardings as queries
from apps.onboarding.services import accounts, emails, filing, forms
from apps.onboarding.services.common import OPEN, allowed, audit, locked
from apps.onboarding.services.names import download_name, suggested_address
from apps.people.queries import employees, users
from apps.people.services import employees as employee_services
from apps.people.services.common import found, today, write_transaction
from apps.people.services.company_email import company_domain
from apps.people.services.users import check_role, deactivate
from apps.recruitment.integrations.http import ProviderError


def checked_email(value):
    value = value.strip().lower()
    try:
        validate_email(value)
    except ValidationError as exc:
        raise HttpError(400, 'A valid email address is required') from exc
    if value.rsplit('@', 1)[-1] in settings.GOOGLE_ALLOWED_DOMAINS:
        raise HttpError(400, 'Use the private address of the new joiner, not a company one')
    return value


def check_place(values):
    """Team, manager and joining date have to be usable for an employee record later."""
    employee_services.validate({'job_title': values['job_title'], 'joined_on': values['joining_on'] or today(),
                                'team_id': values['team_id'], 'manager_id': values['manager_id'], 'meeting_provider': 'google_meet'})


def due_day(joining_on):
    """A week before joining, but always a few days to fill the forms in."""
    if joining_on is None:
        return today() + timedelta(days=7)
    return max(joining_on - timedelta(days=7), today() + timedelta(days=2))


# ---------- the company address ----------
def full_address(name):
    email = f'{name.strip().lower()}@{company_domain()}'
    try:
        validate_email(email)
    except ValidationError as exc:
        raise HttpError(400, 'Use letters, numbers and dots for the company address') from exc
    return email


def free_address(name, *, contact_email, onboarding_id=None):
    email = full_address(name)
    if queries.address_is_used(email, contact_email=contact_email, onboarding_id=onboarding_id):
        raise HttpError(409, f'{email} is or was already used. Choose another address')
    return email


def candidate_email(actor, application_id):
    if application_id is None:
        return None
    require_permission(actor, P.CANDIDATES_READ)
    return found(queries.candidate(application_id), 'Application')['email']


def address_taken(email, contact):
    """Used here, or in Google Workspace by somebody else. HR cannot change a suggested address, so it has to be free there
    too. When Google cannot be asked, the account step finds out."""
    if queries.address_is_used(email, contact_email=contact):
        return True
    if not live() or (contact and queries.earlier_login(email, contact)):
        return False
    try:
        return google_directory.find(email) is not None
    except ProviderError:
        return False


def address(actor, *, name, full_name, application_id):
    """Check one address, or suggest a free one for a name. In live mode Google is asked too."""
    actor = allowed(actor, P.ONBOARDING_CREATE)
    contact = candidate_email(actor, application_id)

    def is_used(email):
        return queries.address_is_used(email, contact_email=contact)
    if not name:
        suggested = suggested_address(full_name, company_domain(), lambda email: address_taken(email, contact))
        return {'email': suggested, 'free': True, 'checked_google': False}
    email = full_address(name)
    if is_used(email):
        return {'email': email, 'free': False, 'checked_google': False}
    if not live():
        return {'email': email, 'free': True, 'checked_google': False}
    try:
        return {'email': email, 'free': google_directory.find(email) is None, 'checked_google': True}
    except ProviderError:
        return {'email': email, 'free': True, 'checked_google': False}


# ---------- start ----------
@write_transaction
def start(actor, payload):
    """After an accepted offer, or by hand for somebody who was hired without the ATS."""
    actor = allowed(actor, P.ONBOARDING_CREATE)
    values = dict(payload)
    # The login is an account, so this needs the same access as Add person.
    require_account_manager(actor, values['role'], P.PEOPLE_CREATE)
    if values['role'] != 'employee':
        require_permission(actor, P.ROLES_UPDATE)
    check_role(actor, role=values['role'], custom_role_id=None)
    application_id, phone = values['application_id'], None
    if application_id is not None:
        require_permission(actor, P.CANDIDATES_UPDATE)
        candidate = found(queries.candidate(application_id), 'Application')
        if candidate['step'] != 'accepted' or candidate['joined_at']:
            raise HttpError(409, 'Only somebody who accepted an offer can start here')
        if (row := queries.of_application(application_id)) and row['status'] != 'stopped':
            raise HttpError(409, 'The onboarding of this person was already started')
        phone = indian_mobile(candidate['phone'])  # Anything else they type themselves.
        values.update(full_name=candidate['full_name'], job_title=candidate['job_title'],
                      contact_email=values['contact_email'] or candidate['email'], joining_on=values['joining_on'] or candidate['joining_on'])
        queries.move_joining(application_id, values['joining_on'])
    if not (values['full_name'] and values['job_title'] and values['contact_email']):
        raise HttpError(400, 'Name, job title and private email address are needed')
    if values['joining_on'] is None:
        raise HttpError(400, 'Choose the joining date')
    email = checked_email(values['contact_email'])
    if (other := queries.open_for_email(email)) is not None:
        raise HttpError(409, f"The onboarding of {other['full_name']} with this email address is already open")
    if (works := queries.employee_with(email)) is not None:
        raise HttpError(409, f"{works['name']} {'works here already' if works['is_active'] else 'worked here before'}. "
                             'Change their record under People instead')
    check_place(values)
    chosen = forms.chosen(actor, values['forms'])
    onboarding_id = queries.create({
        'application_id': application_id, 'is_practice': practice(), 'full_name': values['full_name'], 'contact_email': email,
        'job_title': values['job_title'], 'joining_on': values['joining_on'], 'team_id': values['team_id'], 'manager_id': values['manager_id'],
        'due_on': values['due_on'] or due_day(values['joining_on']), 'hr_id': actor.id,
        'company_email': free_address(values['company_name'], contact_email=email), 'role': values['role'],
        'google_by_hand': not values['create_google'],
    })
    queries.copy_forms(onboarding_id, chosen, {'name': values['full_name'], 'phone': phone})
    audit(actor.id, 'started', onboarding_id, application_id=application_id, practice=practice(), create_google=values['create_google'],
          forms=', '.join(form['name'] for form in chosen))
    # In live mode the job makes the account within a minute.
    return result(actor, onboarding_id, accounts.practice_accounts(actor, queries.get(onboarding_id)) if practice() else ())


# ---------- read ----------
def overview(actor):
    actor = allowed(actor)
    waiting = queries.to_start() if has_permission(actor, P.CANDIDATES_READ) else []
    return {'practice': practice(), 'can_start': has_permission(actor, P.PEOPLE_CREATE) and has_permission(actor, P.ONBOARDING_CREATE), 'items': queries.everyone(), 'to_start': waiting}


def setup(actor, application_id):
    """What the pop-up needs to start somebody."""
    actor = allowed(actor, P.ONBOARDING_CREATE)
    candidate = None
    if application_id is not None:
        contact = candidate_email(actor, application_id)
        row = queries.candidate(application_id)
        candidate = {'full_name': row['full_name'], 'job_title': row['job_title'], 'contact_email': contact, 'joining_on': row['joining_on'],
                     'suggested_email': suggested_address(row['full_name'], company_domain(),
                                                          lambda email: address_taken(email, contact))}
    return {'practice': practice(), 'teams': queries.teams(), 'company_domain': company_domain(), 'candidate': candidate}


def detail(actor, onboarding_id):
    actor = allowed(actor)
    return page(actor, found(queries.get(onboarding_id), 'New joiner'))


def page(actor, person):
    return {**person, 'company_domain': company_domain(), 'answers': queries.answers(person['id']),
            'can_create': has_permission(actor, P.PEOPLE_CREATE)}


def result(actor, onboarding_id, would=()):
    return {'joiner': page(actor, queries.get(onboarding_id)), 'would': list(would)}


# ---------- change and send ----------
@write_transaction
def patch(actor, onboarding_id, changes):
    actor = allowed(actor, P.ONBOARDING_UPDATE)
    person = locked(onboarding_id, 'needs_help', 'sent', 'to_verify', 'sent_back', actor=actor)
    new = {**person, **changes}
    check_place(new)
    if new['due_on'] is None:
        raise HttpError(400, 'Choose until when the forms are needed')
    if new['role'] != person['role']:
        require_account_manager(actor, new['role'], P.ROLES_UPDATE)
        check_role(actor, role=new['role'], custom_role_id=None)
    if 'contact_email' in changes and (email := checked_email(changes['contact_email'] or '')) != person['contact_email']:
        if queries.open_for_email(email) is not None:
            raise HttpError(409, 'Another new joiner has this email address')
        queries.set_contact_email(onboarding_id, email)
        # Whoever got the old link must not be able to use it any more.
        queries.update(onboarding_id, link_version=person['link_version'] + 1)
    queries.update(onboarding_id, **{key: new[key] for key in ('team_id', 'manager_id', 'due_on', 'joining_on', 'role')})
    if person['application_id'] and 'joining_on' in changes:
        queries.move_joining(person['application_id'], changes['joining_on'])
    audit(actor.id, 'changed', onboarding_id, fields=', '.join(sorted(changes)))
    return result(actor, onboarding_id)


@write_transaction
def send_again(actor, onboarding_id):
    """The email with how to sign in. If the first password was seen but never used, there is a new one."""
    actor = allowed(actor, P.ONBOARDING_UPDATE)
    person = locked(onboarding_id, *emails.HAS_LOGIN, actor=actor)
    if not person['google_by_hand'] and not person['has_signed_in'] and queries.first_password(onboarding_id)['first_password'] is None:
        password = accounts.new_password()
        if not person['is_practice']:
            try:
                google_directory.set_password(person['google_id'], password)
            except ProviderError as exc:
                raise HttpError(503, 'Google does not answer right now. Please try again') from exc
        queries.set_first_password(onboarding_id, password, timezone.now() + timedelta(days=accounts.PASSWORD_DAYS))
    queries.update(onboarding_id, link_version=person['link_version'] + 1,
                   link_until=timezone.now() + timedelta(days=accounts.PASSWORD_DAYS))
    audit(actor.id, 'sent_again', onboarding_id)
    person = queries.get(onboarding_id)
    if person['is_practice']:
        return result(actor, onboarding_id, [emails.would_email(person, 'form')])
    emails.queue(person, 'form', actor_id=actor.id)
    return result(actor, onboarding_id)


def practice_link(actor, onboarding_id):
    """Only in practice mode, where the email that would contain it is not sent."""
    allowed(actor, P.ONBOARDING_UPDATE)
    person = found(queries.get(onboarding_id), 'New joiner')
    if not practice() or not person['is_practice'] or person['status'] not in emails.HAS_LOGIN:
        raise HttpError(404, 'The link is only in the email')
    return {'path': emails.link_path(person['id'], person['link_version'])}


# ---------- check ----------
@write_transaction
def check(actor, onboarding_id, *, answer_ids, state, reason):
    actor = allowed(actor, P.ONBOARDING_UPDATE)
    person = locked(onboarding_id, 'to_verify', 'done', actor=actor)
    known = {row['id']: row for row in queries.answers(onboarding_id)}
    if not set(answer_ids) <= known.keys():
        raise HttpError(404, 'Answer not found')
    if (state == 'again') != bool(reason):
        raise HttpError(400, 'Say what has to be corrected')
    if person['status'] == 'done' and not all(known[answer_id]['files'] for answer_id in answer_ids):
        raise HttpError(409, 'Only documents can still be checked')
    queries.check(answer_ids, state, reason, actor.id)
    audit(actor.id, 'checked', onboarding_id, answers=len(answer_ids), state=state)
    if person['status'] == 'done' and state == 'again':
        # They work here already, so there is no form to send back. It opens under My profile.
        for answer_id in answer_ids:
            notify(dedupe_key=f'onboarding:{answer_id}:again:{timezone.now():%Y%m%d%H%M%S}', user_id=person['user_id'], kind='onboarding',
                   title=f"Please upload this document again: {known[answer_id]['label']}", link=emails.DOCUMENTS)
    return result(actor, onboarding_id)


@write_transaction
def send_back(actor, onboarding_id):
    actor = allowed(actor, P.ONBOARDING_UPDATE)
    person = locked(onboarding_id, 'to_verify', actor=actor)
    again = [row for row in queries.answers(onboarding_id) if row['state'] == 'again']
    if not again:
        raise HttpError(400, 'Choose at least one answer that has to be corrected')
    queries.update(onboarding_id, status='sent_back', reminded_on=today())
    audit(actor.id, 'sent_back', onboarding_id, answers=len(again))
    # Their page asks for the corrections from now on. The email is for whoever has it closed.
    if not person['is_practice']:
        emails.queue({**person, 'status': 'sent_back'}, 'again', actor_id=actor.id)
    return result(actor, onboarding_id)


def open_file(actor, file_id):
    """One decrypted file. Every opening is recorded with who and when."""
    actor = allowed(actor)
    file = found(files.get(file_id), 'File')
    content = filing.read(file)
    _record_opened(actor, file)
    named = files.described(file_id)
    return {**file, 'content': content, 'file_name': download_name(named['full_name'], named)}


@audited_transaction
def _record_opened(actor, file):
    audit(actor.id, 'file_opened', file['onboarding_id'], file_id=file['id'])


# ---------- verify ----------
def employee_values(person, answers):
    """The employee record: the plan of HR and what the new joiner filled in."""
    given = {row['fills']: row['value'] for row in answers if row['fills'] and row['value']}
    given.pop('name', None)
    return {**given, 'job_title': person['job_title'], 'joined_on': person['joining_on'], 'team_id': person['team_id'],
            'manager_id': person['manager_id'], 'meeting_provider': 'google_meet', 'personal_email': person['contact_email'],
            **{key: timezone.datetime.fromisoformat(given[key]).date() for key in ('date_of_birth', 'wedding_date') if key in given}}


@write_transaction
def verify(actor, onboarding_id, *, joining_on):
    """HR has checked everything: the employee record is made and the whole intranet opens for the new joiner."""
    actor = allowed(actor, P.VERIFY_JOINERS)
    person = locked(onboarding_id, 'to_verify', actor=actor)
    require_account_manager(actor, person['role'], P.PEOPLE_CREATE)
    check_role(actor, role=person['role'], custom_role_id=None)
    answers = queries.answers(onboarding_id)
    # A document that is not there yet cannot be checked. HR decides to start them without it, and it is asked for daily.
    if any(row['state'] != 'ok' for row in answers
           if (row['files'] if row['kind'] == 'file' else row['is_required'] or row['value'] or row['later_on'])):
        raise HttpError(409, 'Check every answer first')
    if not person['login_is_active']:
        raise HttpError(409, 'The account of this person was closed under People')
    joining_on = joining_on or person['joining_on']
    if joining_on is None:
        raise HttpError(400, 'Choose the joining date')
    if person['application_id']:
        queries.move_joining(person['application_id'], joining_on)
    name = next((row['value'] for row in answers if row['fills'] == 'name' and row['value']), person['full_name'])
    now, user_id = timezone.now(), person['user_id']
    queries.update(onboarding_id, full_name=name, joining_on=joining_on, verified_by=actor.id, verified_at=now)
    users.update(user_id, name=name, role=person['role'], custom_role_id=None)
    apply_role_access(actor, target_user_id=user_id, role=person['role'], previous_role='employee')
    created = employee_services.create_employee(actor, user_id=user_id, values=employee_values({**person, 'joining_on': joining_on}, answers),
                                                application_id=person['application_id'], from_joiner=True)
    queries.update(onboarding_id, status='done', done_at=now, employee_id=created['id'], manager_id=created['manager_id'], first_password_enc=None)
    queries.open_intranet(user_id)
    audit(actor.id, 'verified', onboarding_id, employee_id=created['id'], role=person['role'])
    # Nobody presses anything for this: verified, and the day has come.
    if person['application_id'] and queries.count_as_joined(person['application_id'], today()):
        audit(actor.id, 'joined', onboarding_id)
    person = queries.get(onboarding_id)
    # Said at once, so that they know where to go. The daily job goes on from tomorrow.
    owed = queries.pending_documents(today(), person['is_practice'], onboarding_id)
    for row in owed:
        emails.ask_for_documents(person, row['user_id'], row['labels'], today(), actor_id=actor.id)
    if person['manager_id'] and (manager := employees.get_record(person['manager_id'])):
        notify(dedupe_key=f'onboarding:{onboarding_id}:manager', user_id=manager['user_id'], kind='onboarding',
               title=f"{name} joins your team on {emails.day(joining_on)} as {person['job_title']}", link='/leave/team')
    if not person['is_practice']:
        emails.queue(person, 'ready', actor_id=actor.id)
        return result(actor, onboarding_id)
    place = ', '.join(value for value in (person['job_title'], person['team_name'], f'joins on {emails.day(joining_on)}') if value)
    return result(actor, onboarding_id, [
        emails.would('Employee record created', f'{name}, {place}'),
        emails.would('The whole intranet is open', person['company_email']),
        emails.would_email(person, 'ready'),
        *([emails.would('A reminder every day until the documents are in', ', '.join(owed[0]['labels']))] if owed else []),
    ])


@write_transaction
def try_again(actor, onboarding_id, *, google_by_hand, company_name):
    """After "Needs help": the reason is fixed, another address is chosen, or HR made the Google account in the Admin console."""
    actor = allowed(actor, P.ONBOARDING_UPDATE)
    person = locked(onboarding_id, 'needs_help')
    require_account_manager(actor, person['role'], P.PEOPLE_CREATE)
    if company_name and person['google_id'] is None:
        queries.update(onboarding_id, company_email=free_address(company_name, contact_email=person['contact_email'], onboarding_id=onboarding_id))
    queries.update(onboarding_id, status='creating', attempts=0, next_attempt_at=timezone.now(), lease_until=None, problem=None,
                   hr_id=actor.id, google_by_hand=google_by_hand or person['google_by_hand'])
    audit(actor.id, 'tried_again', onboarding_id, google_by_hand=google_by_hand)
    return result(actor, onboarding_id)


# ---------- stop ----------
def stop_locked(actor, person):
    """They do not join. The forms and the login close at once, and the job suspends the Google account."""
    if person['status'] == 'creating':
        raise HttpError(409, 'The account is being created right now. Try again in a few minutes')
    if person['employee_id']:
        require_permission(actor, P.PEOPLE_DELETE)
        deactivate(actor, person['user_id'])
    elif person['user_id']:
        # This login never opened anything but the forms, so whoever presses "Mark as No-Show" may close it.
        queries.close_login(person['user_id'])
        audit(actor.id, 'login_closed', person['id'], user_id=person['user_id'])
    queries.update(person['id'], status='stopped', stopped_at=timezone.now(), link_version=person['link_version'] + 1,
                   first_password_enc=None)
    audit(actor.id, 'stopped', person['id'])


def stop_for_application(actor, application_id):
    """Did not join, in the ATS. Needs no access to the documents."""
    row = queries.of_application(application_id)
    if row and row['status'] != 'stopped':
        stop_locked(actor, queries.get(row['id'], lock=True))


@write_transaction
def stop(actor, onboarding_id):
    actor = allowed(actor, P.ONBOARDING_DELETE)
    person = locked(onboarding_id, *OPEN, 'done')
    if person['application_id']:
        raise HttpError(409, 'Press Mark as No-Show on the candidate instead')
    stop_locked(actor, person)
    return result(actor, onboarding_id)

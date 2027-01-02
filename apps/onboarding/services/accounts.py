"""The company account of a new joiner: first Google, then a login that opens only their forms.

In live mode a job does this, because Google can be slow or refuse. Every step can be repeated: Google recognises our own reference,
and the second step is one database transaction.
"""
import logging
import secrets
import string
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from ninja.errors import HttpError

from apps.common.authentication import AuthenticatedUser
from apps.common.db.rls import rls_context
from apps.common.queries.users import get_active_user_with_permissions
from apps.common.services.accounts import create_account
from apps.onboarding.configuration import live
from apps.onboarding.integrations import google_directory
from apps.onboarding.queries import onboardings as queries
from apps.onboarding.services import emails
from apps.onboarding.services.common import audit, locked
from apps.onboarding.services.names import split_name
from apps.people.services.common import write_transaction
from apps.recruitment.integrations.http import ProviderError

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 6
PASSWORD_DAYS = 14
LETTERS = ''.join(sign for sign in string.ascii_letters + string.digits if sign not in 'lIO01')


def new_password():
    """Easy to type from a screen, and far too long to guess."""
    return '-'.join(''.join(secrets.choice(LETTERS) for _ in range(5)) for _ in range(4))


# ---------- the login ----------
def open_login(actor, person):
    """Inside a write transaction. The login has the access of an employee only after HR has verified the forms."""
    earlier = queries.earlier_login(person['company_email'], person['contact_email'])
    if earlier is not None:
        user_id = earlier['id']
        audit(actor.id, 'login_reopened', person['id'], user_id=user_id)
    else:
        user_id = create_account(actor, email=person['company_email'], name=person['full_name'], role='employee')
    queries.link_login(user_id, person['id'], person['full_name'])
    queries.update(person['id'], status='sent', lease_until=None, problem=None, link_until=timezone.now() + timedelta(days=PASSWORD_DAYS))
    audit(actor.id, 'login_opened', person['id'], user_id=user_id)


def practice_accounts(actor, person):
    """Nothing happens at Google. The login is real, in the test database, so that the forms can be tried."""
    if not person['google_by_hand']:
        queries.set_first_password(person['id'], new_password(), timezone.now() + timedelta(days=PASSWORD_DAYS))
    open_login(actor, person)
    return [
        emails.would('Google account would not be created', f"{person['company_email']}: you make it in the Google Admin console")
        if person['google_by_hand'] else emails.would('Google account would be created', person['company_email']),
        emails.would('Intranet login created, for the forms only', person['company_email']),
        emails.would_email(person, 'form'),
    ]


# ---------- the job, live mode only ----------
def create_due(limit=20):
    """Return how many people got their accounts, and how many need help."""
    if not live():
        return 0, 0
    done = helped = 0
    for _ in range(limit):
        person = queries.claim()
        if person is None:
            break
        outcome = create_for(person)
        done += outcome == 'done'
        helped += outcome == 'needs_help'
    return done, helped


def create_for(person):
    try:
        if not person['google_by_hand'] and not person['google_id']:
            if queries.google_accounts_today() >= settings.ONBOARDING_ACCOUNTS_PER_DAY:
                # Not an error of this person, so it does not count as an attempt.
                queries.wait(person['id'], 60, 'daily_limit')
                queries.update(person['id'], attempts=0)
                return 'waiting'
            make_google_account(person)
        finish(person['id'])
        return 'done'
    except ProviderError as exc:
        problem, retry = exc.code, exc.retryable
    except HttpError as exc:
        # These texts are written in this application and contain no personal data.
        problem, retry = f'intranet: {exc.message}', False
    except Exception as exc:  # One faulty record must not stop the others.
        logger.error('Account creation error %s for onboarding %s', type(exc).__name__, person['id'])
        problem, retry = 'unexpected_error', True
    if retry and person['attempts'] < MAX_ATTEMPTS:
        queries.wait(person['id'], 2 ** person['attempts'], problem)
        return 'waiting'
    ask_for_help(person, problem)
    return 'needs_help'


def make_google_account(person):
    # Saved before the call: after a broken connection the account may exist already, with exactly this password.
    with transaction.atomic():
        password = queries.first_password(person['id'])['first_password']
        if password is None:
            password = new_password()
        queries.set_first_password(person['id'], password, timezone.now() + timedelta(days=PASSWORD_DAYS))
    first, last = split_name(person['full_name'])
    google_id = google_directory.create(email=person['company_email'], first_name=first, last_name=last, password=password,
                                        reference=str(person['id']))
    save_google_id(person, google_id)


@write_transaction
def save_google_id(person, google_id):
    queries.update(person['id'], google_id=google_id, google_made_at=timezone.now())
    audit(person['hr_id'], 'google_account_created', person['id'])


@write_transaction
def finish(onboarding_id):
    """The login and the email with how to sign in, both or neither."""
    person = locked(onboarding_id, 'creating')
    row = get_active_user_with_permissions(person['hr_id'])
    if row is None:
        raise HttpError(403, 'Whoever started this has no account any more. Press Try again')
    actor = AuthenticatedUser(row['id'], row['email'], row['name'], row['role'], frozenset(row['permissions']))
    with rls_context(actor.id):
        open_login(actor, person)
    emails.queue(queries.get(onboarding_id), 'form')


@write_transaction
def ask_for_help(person, problem):
    queries.update(person['id'], status='needs_help', problem=problem, lease_until=None)
    audit(None, 'needs_help', person['id'], problem=problem.split(':')[0])
    emails.tell_hr(person, f"The account of {person['full_name']} needs your help", f"help:{timezone.now():%Y%m%d%H%M%S}")


def close_due():
    """Suspend the Google accounts of people who did not join. Nothing is deleted, so a mistake can be undone in the Admin console."""
    if not live():
        return 0
    closed = 0
    for row in queries.google_to_close():
        try:
            google_directory.suspend(row['google_id'])
        except ProviderError as exc:  # Tried again with the next run.
            logger.error('A Google account could not be suspended for onboarding %s: %s', row['id'], exc.code)
            continue
        queries.update(row['id'], google_closed_at=timezone.now())
        closed += 1
    return closed

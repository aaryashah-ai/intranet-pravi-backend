"""Emails of onboarding, and what practice mode shows instead of them.

Links are made while the email is sent, so none is ever in the queue.
"""
import secrets

from django.conf import settings
from django.core import signing
from django.db import transaction
from django.utils import timezone

from apps.common.queries.messaging import enqueue, notify
from apps.onboarding.configuration import live
from apps.onboarding.queries import onboardings as queries
from apps.people.services.common import today
from apps.recruitment.integrations.http import ProviderError
from apps.recruitment.queries import automatic_emails as templates
from apps.recruitment.services import automatic_emails

LINK_SALT = 'onboarding-link'
FORM_OPEN = ('sent', 'sent_back')
HAS_LOGIN = (*FORM_OPEN, 'to_verify', 'done')
# Which states an email still makes sense in. One that is overtaken by events is not sent.
EMAILS = {'form': HAS_LOGIN, 'again': ('sent_back',), 'reminder': FORM_OPEN, 'ready': ('done',), 'documents': ('done',)}
PROFILE = '/settings/profile'
DOCUMENTS = '/settings/documents'  # Where somebody who works here uploads what is still owed.


def day(value):
    return f'{value.day} {value:%B %Y}'


def first_name(person):
    return person['full_name'].split()[0]


def link_key(onboarding_id, version):
    return signing.dumps([str(onboarding_id), version], salt=LINK_SALT)


def link_path(onboarding_id, version):
    # After the # it is never sent to a server, so it does not end up in a log.
    return f'/welcome#{link_key(onboarding_id, version)}'


def template(kind):
    """The wording, which can be changed under Email templates."""
    key = f'onboarding_{kind}'
    return automatic_emails.current(key, templates.get(key))


def values(person):
    contact = person['hr_name']
    return {
        'recipient_name': first_name(person), 'job_title': person['job_title'], 'company_email': person['company_email'],
        'joining_date': day(person['joining_on']) if person['joining_on'] else 'Not fixed yet', 'due_date': day(person['due_on']),
        'password_step': f'{contact} gives you your first password' if person['google_by_hand'] else 'The first button shows your first password, once',
        'hr_name': contact, 'sign_in_link': settings.SITE_URL + link_path(person['id'], person['link_version']), 'portal_link': f'{settings.SITE_URL}/',
    }


def queue(person, kind, *, actor_id=None):
    """Live mode only. The queue knows the person and the kind of email, never the link."""
    if not template(kind)['is_active']:
        return
    enqueue(dedupe_key=f"onboarding:{person['id']}:{kind}:{secrets.token_hex(8)}", application_id=person['application_id'], created_by=actor_id,
            # Once they work here, they read their company mail.
            channel='email', to_email=person['company_email' if kind == 'documents' else 'contact_email'], subject='Your onboarding at Pravi', body='Your onboarding at Pravi.',
            reply_to=person['hr_email'] if person['hr_in_charge'] else None,
            data={'onboarding': str(person['id']), 'email': kind, 'version': person['link_version']})


@transaction.atomic
def finished(data):
    """Subject, page and plain text of a queued email, made at the moment it is sent."""
    person, kind = queries.get(data['onboarding'], lock=True), data['email']
    if person is None or person['is_practice'] or person['status'] not in EMAILS[kind] or person['link_version'] != data['version']:
        raise ProviderError('onboarding_moved_on', retryable=False)
    extra = {}
    if kind == 'documents':
        # Read when it is sent, so a document uploaded meanwhile is not asked for.
        owed = queries.pending_documents(today(), False, person['id'])
        if not owed:
            raise ProviderError('onboarding_moved_on', retryable=False)
        extra = {'document_list': automatic_emails.list_block(owed[0]['labels']), 'portal_link': settings.SITE_URL + DOCUMENTS}
    email = automatic_emails.compose(f'onboarding_{kind}', {**values(person), **extra})
    if email is None:
        raise ProviderError('email_switched_off', retryable=False)
    return email['subject'], email['body_html'], email['body']


# ---------- staff ----------
def tell_hr(person, title, key):
    """In the portal only, and only for people who may open the page behind the link."""
    for user_id in [person['hr_id']] if person['hr_in_charge'] else queries.stand_ins():
        notify(dedupe_key=f"onboarding:{person['id']}:{key}" + ('' if person['hr_in_charge'] else f':{user_id}'), user_id=user_id,
               kind='onboarding', title=title, link=f"/people/joiners/{person['id']}")


def ask_for_documents(person, user_id, labels, day, *, actor_id=None):
    """A notice in the portal, and in live mode an email, about documents still owed. Once a day a person."""
    what = 'this document' if len(labels) == 1 else f'these {len(labels)} documents'
    notify(dedupe_key=f"onboarding:{person['id']}:documents:{day}", user_id=user_id, kind='onboarding',
           title=f"Please upload {what}: {', '.join(labels)}", link=DOCUMENTS)
    if live():
        queue(person, 'documents', actor_id=actor_id)
    queries.update(person['id'], reminded_on=day)


# ---------- practice ----------
def would(title, detail=''):
    return {'title': title, 'detail': detail}


def would_email(person, kind):
    email = template(kind)
    subject = automatic_emails.fill(email['subject'], '', values(person))['subject']
    if not email['is_active']:
        return would('No email, because it is switched off', subject)
    return would('Email would be sent', f"To {person['contact_email']}: {subject}")

"""The private page behind the first email: the company address and the first password, for somebody who cannot sign in yet.

Whoever has the link can open it. So the password is shown only once, only after a click, and never in the email. The link ends after
14 days, and at once when HR sends a new one, changes the private address or marks that they did not join.
"""
import hashlib
import hmac
from uuid import UUID

from django.conf import settings
from django.core import signing
from django.utils import timezone
from ninja.errors import HttpError

from apps.common.db.rls import onboarding_context
from apps.onboarding.configuration import practice, require_on
from apps.onboarding.queries import onboardings as queries
from apps.onboarding.services import emails
from apps.recruitment.queries.protection import take_rate_slot

PER_MINUTE = 30
CLOSED = 'This link does not work any more. Please ask your contact at Pravi for a new one'


def limit(request):
    # REMOTE_ADDR is set by the trusted proxy, as for the careers page.
    peer = f"welcome:{request.META.get('REMOTE_ADDR', 'unknown')}"
    key = hmac.new(settings.SECRET_KEY.encode(), peer.encode(), hashlib.sha256).hexdigest()
    if take_rate_slot(key, timezone.now().replace(second=0, microsecond=0), PER_MINUTE) is None:
        raise HttpError(429, 'Too many tries. Please wait a minute')


def read_key(key):
    try:
        onboarding_id, version = signing.loads(key, salt=emails.LINK_SALT)
        return UUID(onboarding_id), int(version)
    except (signing.BadSignature, ValueError, TypeError) as exc:
        raise HttpError(404, CLOSED) from exc


def check(onboarding_id, version):
    """Lock the row. Call it inside onboarding_context."""
    row = queries.link(onboarding_id)
    if (row is None or row['link_version'] != version or row['status'] not in emails.HAS_LOGIN or row['is_practice'] != practice()
            or row['link_until'] is None or row['link_until'] <= timezone.now()):
        raise HttpError(404, CLOSED)


def details(request, key):
    require_on()
    limit(request)
    onboarding_id, version = read_key(key)
    with onboarding_context(onboarding_id):
        check(onboarding_id, version)
        person = queries.get(onboarding_id)
        return {'practice': person['is_practice'], 'full_name': person['full_name'], 'job_title': person['job_title'],
                'joining_on': person['joining_on'], 'due_on': person['due_on'], 'hr_name': person['hr_name'],
                'company_email': person['company_email'], 'by_hand': person['google_by_hand']}


def show_password(request, key):
    """Once. After that only the new joiner knows it, and Google asks for a new one at the first sign-in."""
    require_on()
    limit(request)
    onboarding_id, version = read_key(key)
    with onboarding_context(onboarding_id):
        check(onboarding_id, version)
        password = queries.first_password(onboarding_id)
        shown = password['first_password'] if password['first_password_until'] and password['first_password_until'] > timezone.now() else None
        if shown:
            queries.update(onboarding_id, first_password_enc=None)
        return {'password': shown}

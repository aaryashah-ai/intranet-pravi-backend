"""Which mode onboarding runs in, and the startup check for the real one."""
import base64
import json
from urllib.parse import urlsplit

from django.conf import settings
from ninja.errors import HttpError

NEEDED = (
    'GOOGLE_WORKSPACE_KEY', 'GOOGLE_WORKSPACE_DOMAIN', 'GOOGLE_WORKSPACE_UNIT', 'DOCUMENTS_BUCKET', 'DOCUMENTS_KEY_ID',
    'DOCUMENTS_KEY_SECRET', 'DOCUMENTS_CLEANUP_KEY_ID', 'DOCUMENTS_CLEANUP_KEY_SECRET', 'ONBOARDING_NOTICE_VERSION',
    'ONBOARDING_NOTICE_TEXT', 'SITE_URL', 'SMTP_HOST', 'EMAIL_FROM',
)


def practice():
    """Pop-ups instead of accounts, emails and S3. Always so on staging and on a developer's computer."""
    return settings.ONBOARDING_MODE == 'practice'


def live():
    return settings.ONBOARDING_MODE == 'live'


def is_on():
    return practice() or live()


def require_on():
    if not is_on():
        raise HttpError(404, 'Onboarding is not switched on')


def service_account(value):
    """The key file that Google gave out, stored as base64 so that it fits into one setting."""
    try:
        key = json.loads(base64.b64decode(value, validate=True))
    except ValueError as exc:
        raise RuntimeError('GOOGLE_WORKSPACE_KEY must be the key file of the service account as base64.') from exc
    if not isinstance(key, dict) or not {'client_email', 'private_key', 'token_uri'} <= key.keys():
        raise RuntimeError('GOOGLE_WORKSPACE_KEY is not the key file of a service account.')
    return key


def validate_onboarding(values):
    """Refuse to start half-configured: a real person would be the first one to notice."""
    missing = [name for name in NEEDED if not values[name]]
    if missing:
        raise RuntimeError(f"ONBOARDING_LIVE needs {', '.join(missing)}.")
    service_account(values['GOOGLE_WORKSPACE_KEY'])
    if values['GOOGLE_WORKSPACE_DOMAIN'] not in values['GOOGLE_ALLOWED_DOMAINS']:
        raise RuntimeError('GOOGLE_WORKSPACE_DOMAIN must be one of GOOGLE_ALLOWED_DOMAINS, or new people cannot sign in.')
    if not values['GOOGLE_WORKSPACE_UNIT'].startswith('/') or values['GOOGLE_WORKSPACE_UNIT'] == '/':
        raise RuntimeError('GOOGLE_WORKSPACE_UNIT must be the path of the unit for new people, such as /New joiners.')
    if values['DOCUMENTS_KEY_ID'] == values['DOCUMENTS_CLEANUP_KEY_ID']:
        raise RuntimeError('The key that deletes documents must not be the key of the website.')
    if urlsplit(values['SITE_URL']).scheme != 'https':
        raise RuntimeError('SITE_URL must be an https address.')

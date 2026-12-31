"""Google Workspace accounts, in live mode only. The service account may read, create and change users, never delete one."""
from urllib.parse import quote

from django.conf import settings
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request
from google.oauth2.service_account import Credentials

from apps.onboarding.configuration import live, service_account
from apps.recruitment.integrations.http import ProviderError, body, call

USERS = 'https://admin.googleapis.com/admin/directory/v1/users'
SCOPE = 'https://www.googleapis.com/auth/admin.directory.user'
REFERENCE = 'pravi_intranet'


def headers():
    if not live():
        raise RuntimeError('Google accounts are only for live mode')  # A second lock behind the switch.
    credentials = Credentials.from_service_account_info(
        service_account(settings.GOOGLE_WORKSPACE_KEY), scopes=[SCOPE], subject=settings.GOOGLE_WORKSPACE_ADMIN or None)
    try:
        credentials.refresh(Request())
    except GoogleAuthError as exc:
        raise ProviderError('google_auth_failed') from exc
    return {'Authorization': f'Bearer {credentials.token}'}


def find(email):
    """The account with this address, also as a second address of somebody, or None."""
    response = call('google', 'GET', f'{USERS}/{quote(email, safe="")}', allow=(404,), headers=headers())
    return None if response.status_code == 404 else body('google', response)


def is_ours(user, reference):
    return any(item.get('customType') == REFERENCE and item.get('value') == reference for item in user.get('externalIds') or ())


def refusal(response):
    """A fixed code for the reason, because Google's own text can contain the address."""
    try:
        text = str(response.json().get('error', {}).get('message', '')).lower()
    except (ValueError, AttributeError):
        text = ''
    if 'user limit' in text or 'license' in text:
        return ProviderError('google_no_licence', retryable=False)
    if 'quota' in text or 'rate limit' in text:
        return ProviderError('google_busy')
    if response.status_code == 403:
        return ProviderError('google_not_allowed', retryable=False)
    return ProviderError('google_refused', retryable=False)


def create(*, email, first_name, last_name, password, reference):
    """Return Google's ID of the account. Safe to repeat: an account with our reference is the one we made before."""
    response = call('google', 'POST', USERS, allow=(400, 403, 409, 412), headers=headers(), json={
        'primaryEmail': email, 'name': {'givenName': first_name, 'familyName': last_name},
        'password': password, 'changePasswordAtNextLogin': True, 'orgUnitPath': settings.GOOGLE_WORKSPACE_UNIT,
        'externalIds': [{'type': 'custom', 'customType': REFERENCE, 'value': reference}],
    })
    if response.status_code == 409:
        user = find(email)
        if user is None or not is_ours(user, reference):
            raise ProviderError('google_address_taken', retryable=False)
    elif response.status_code >= 400:
        raise refusal(response)
    else:
        user = body('google', response)
    if not isinstance(user.get('id'), str) or not user['id']:
        raise ProviderError('google_invalid_response')
    return user['id']


def change(google_id, values):
    response = call('google', 'PUT', f'{USERS}/{quote(google_id, safe="")}', allow=(400, 403, 404, 412), headers=headers(), json=values)
    if response.status_code >= 400:
        raise refusal(response)


def suspend(google_id):
    """Nobody can sign in any more, and everything in the account stays."""
    change(google_id, {'suspended': True})


def set_password(google_id, password):
    change(google_id, {'password': password, 'changePasswordAtNextLogin': True})

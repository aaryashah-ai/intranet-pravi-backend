import base64
import os
import subprocess
import sys
from uuid import uuid4

import pytest
from django.core.exceptions import ImproperlyConfigured

from apps.common.security import crypto, signatures
from apps.common.security.fields import EMPLOYEES
from apps.common.security.keys import validate_keys

ROW = uuid4()
CONTEXT = {'table': 'employees', 'column': 'phone', 'row_id': ROW}


def key(letter):
    return base64.b64encode(letter.encode() * 32).decode()


def test_round_trip_uses_a_new_nonce_each_time():
    first, second = crypto.encrypt('આભાર 123', **CONTEXT), crypto.encrypt('આભાર 123', **CONTEXT)
    assert first != second and first.startswith('v1:')
    assert crypto.decrypt(first, **CONTEXT) == crypto.decrypt(second, **CONTEXT) == 'આભાર 123'
    assert crypto.decrypt_bytes(crypto.encrypt_bytes(b'\x00:file', **CONTEXT), **CONTEXT) == b'\x00:file'


@pytest.mark.parametrize('change', [{'table': 'candidates'}, {'column': 'address'}, {'row_id': uuid4()}])
def test_value_copied_elsewhere_is_rejected(change):
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt(crypto.encrypt('secret', **CONTEXT), **{**CONTEXT, **change})


@pytest.mark.parametrize('token', ['', 'v1:', 'v1:!!!', 'v9:' + 'A' * 60, 'plain text', 'v1:' + 'A' * 60])
def test_damaged_values_are_rejected_without_revealing_them(token):
    with pytest.raises(crypto.DecryptionError) as error:
        crypto.decrypt(token, **CONTEXT)
    assert not token or token not in str(error.value)


def test_old_keys_stay_readable_and_new_writes_use_the_first_key(settings):
    settings.PII_ENCRYPTION_KEYS = f"v1:{key('a')}"
    old = crypto.encrypt('secret', **CONTEXT)
    settings.PII_ENCRYPTION_KEYS = f"v2:{key('b')}, v1:{key('a')}"
    assert crypto.decrypt(old, **CONTEXT) == 'secret'
    assert crypto.encrypt('secret', **CONTEXT).startswith('v2:')
    settings.PII_ENCRYPTION_KEYS = f"v2:{key('b')}"
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt(old, **CONTEXT)


def test_blind_index_normalizes_and_separates_fields():
    index = crypto.blind_index(' Person@Example.test ', field='candidates.email')
    assert index == crypto.blind_index('person@example.test', field='candidates.email')
    assert index != crypto.blind_index('person@example.test', field='employees.personal_email')


def test_seal_keeps_null_and_restores_types():
    row = {'id': ROW, **dict.fromkeys(EMPLOYEES.columns), **EMPLOYEES.seal(ROW, {'date_of_birth': '1990-02-03'})}
    opened = EMPLOYEES.open(row)
    assert opened['date_of_birth'].isoformat() == '1990-02-03' and opened['phone'] is None
    assert not any(name.endswith(('_enc', '_hmac')) for name in opened)


@pytest.mark.parametrize('name,value', [
    ('PII_ENCRYPTION_KEYS', ''), ('PII_ENCRYPTION_KEYS', 'v1:short'), ('PII_ENCRYPTION_KEYS', key('a')),
    ('PII_ENCRYPTION_KEYS', f"v1:{key('a')},v1:{key('b')}"), ('PII_BLIND_INDEX_KEY', ''),
    ('PII_BLIND_INDEX_KEY', base64.b64encode(b'short').decode()), ('AUDIT_HMAC_KEYS', ''),
])
def test_invalid_keys_are_refused(settings, name, value):
    setattr(settings, name, value)
    with pytest.raises(ImproperlyConfigured) as error:
        validate_keys()
    assert not value or value not in str(error.value)


def test_reused_and_published_keys_are_refused(settings):
    with pytest.raises(ImproperlyConfigured, match='Published'):
        validate_keys(production=True)
    settings.AUDIT_HMAC_KEYS = 'v1:' + settings.PII_BLIND_INDEX_KEY
    with pytest.raises(ImproperlyConfigured, match='different'):
        validate_keys()


PRODUCTION = {
    'DJANGO_SETTINGS_MODULE': 'config.settings.production',
    'DJANGO_SECRET_KEY': 'synthetic', 'DJANGO_ALLOWED_HOSTS': 'intranet.example.test', 'GOOGLE_CLIENT_ID': 'synthetic',
    'GOOGLE_CLIENT_SECRET': 'synthetic', 'GOOGLE_ALLOWED_DOMAINS': 'example.test',
    'GOOGLE_REDIRECT_URI': 'https://intranet.example.test/accounts/google/callback/',
    'DB_SSL_ROOT_CERT': '/etc/pravi/ca.pem', 'PII_ENCRYPTION_KEYS': f"v1:{key('a')}",
    'PII_BLIND_INDEX_KEY': key('b'), 'AUDIT_HMAC_KEYS': f"v1:{key('c')}",
}


@pytest.mark.parametrize('change,message', [
    ({}, None), ({'DB_SSL_ROOT_CERT': ''}, 'DB_SSL_ROOT_CERT'), ({'DEV_AUTH_ENABLED': 'True'}, 'DEV_AUTH_ENABLED'),
    ({'PII_ENCRYPTION_KEYS': ''}, 'PII_ENCRYPTION_KEYS'), ({'AUDIT_HMAC_KEYS': f"v1:{key('a')}"}, 'different'),
])
def test_production_settings_guards(change, message):
    environment = {**{k: v for k, v in os.environ.items() if k != 'DEV_AUTH_ENABLED'}, **PRODUCTION, **change}
    code = 'from django.conf import settings as s; print(s.DATABASES["default"]["OPTIONS"]["sslmode"], s.DEV_AUTH_ENABLED)'
    result = subprocess.run([sys.executable, '-c', code], env=environment, capture_output=True, text=True, timeout=60)
    if message:
        assert result.returncode != 0 and message in result.stderr
    else:
        assert result.stdout.split() == ['verify-full', 'False'], result.stderr


def test_development_starts_without_configured_keys():
    environment = {**os.environ, 'DJANGO_SETTINGS_MODULE': 'config.settings.development',
                   'DJANGO_SECRET_KEY': 'synthetic', 'PII_ENCRYPTION_KEYS': '', 'PII_BLIND_INDEX_KEY': '', 'AUDIT_HMAC_KEYS': ''}
    code = 'from django.conf import settings as s; print(s.PII_ENCRYPTION_KEYS[:3])'
    result = subprocess.run([sys.executable, '-c', code], env=environment, capture_output=True, text=True, timeout=60)
    assert result.stdout.strip() == 'v1:', result.stderr


def test_webhook_signatures():
    # Published example from Slack's request-verification documentation.
    values = {'secret': '8f742231b10e8888abcd99yyyzzz85a5', 'timestamp': '1531420618', 'now': 1531420620,
              'body': (b'token=xyzz0WbapA4vBCDEFasx0q6G&team_id=T1DC2JH3J&team_domain=testteamnow&channel_id=G8PSS9T3V'
                       b'&channel_name=foobar&user_id=U2CERLKJA&user_name=roadrunner&command=%2Fwebhook-collect&text='
                       b'&response_url=https%3A%2F%2Fhooks.slack.com%2Fcommands%2FT1DC2JH3J%2F397700885554%2F96rGlfmibIGlgcZRskXaIFfN'
                       b'&trigger_id=398738663015.47445629121.803a0bc887a14d10d2c447fce8b6703c'),
              'signature': 'v0=a2114d57b48eac39b9ad189dd8316235a7b4a8d21a10bd27519666489c69b503'}
    check = signatures.valid_timestamped_signature
    assert check(**values)
    for change in ({'body': b'changed'}, {'now': 1531420618 + 301}, {'secret': ''}, {'timestamp': 'x'},
                   {'signature': 'v0=é'}, {'signature': None}, {'secret': 'other'}):
        assert not check(**{**values, **change})
    assert signatures.valid_channel_token('abc', 'abc')
    assert not signatures.valid_channel_token('abc', 'abd') and not signatures.valid_channel_token('', '')
    assert signatures.token_hash('token') != 'token' and len(signatures.token_hash('token')) == 64

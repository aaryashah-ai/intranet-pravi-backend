"""The switch itself, by starting the real settings files: only production can be live, and never half configured."""
import base64
import json
import os
import subprocess
import sys

import pytest
from django.conf import settings

COMPANY = {
    'DJANGO_SECRET_KEY': 'x' * 60, 'DJANGO_ALLOWED_HOSTS': 'intranet.example.test', 'SITE_URL': 'https://intranet.example.test',
    'DJANGO_CSRF_TRUSTED_ORIGINS': 'https://intranet.example.test', 'DB_SSL_ROOT_CERT': '/ca.pem', 'GOOGLE_CLIENT_ID': 'id',
    'GOOGLE_CLIENT_SECRET': 'secret', 'GOOGLE_ALLOWED_DOMAINS': 'example.test',
    'GOOGLE_REDIRECT_URI': 'https://intranet.example.test/accounts/google/callback/',
    'PII_ENCRYPTION_KEYS': f'v1:{base64.b64encode(b"a" * 32).decode()}', 'PII_BLIND_INDEX_KEY': base64.b64encode(b'b' * 32).decode(),
    'AUDIT_HMAC_KEYS': f'v1:{base64.b64encode(b"c" * 32).decode()}',
}
LIVE = {
    'ONBOARDING_LIVE': 'true', 'SMTP_HOST': 'smtp.example.test', 'EMAIL_FROM': 'Pravi <intranet@example.test>',
    'GOOGLE_WORKSPACE_KEY': base64.b64encode(json.dumps({'client_email': 'a', 'private_key': 'b', 'token_uri': 'c'}).encode()).decode(),
    'GOOGLE_WORKSPACE_DOMAIN': 'example.test', 'GOOGLE_WORKSPACE_UNIT': '/New joiners', 'DOCUMENTS_BUCKET': 'bucket',
    'DOCUMENTS_KEY_ID': 'one', 'DOCUMENTS_KEY_SECRET': 'x', 'DOCUMENTS_CLEANUP_KEY_ID': 'two', 'DOCUMENTS_CLEANUP_KEY_SECRET': 'y',
    'ONBOARDING_NOTICE_VERSION': 'v1', 'ONBOARDING_NOTICE_TEXT': 'Notice',
}


def start(module, **values):
    kept = {key: os.environ[key] for key in ('PATH', 'SYSTEMROOT', 'PYTHONPATH') if key in os.environ}
    return subprocess.run(
        [sys.executable, '-c', 'from django.conf import settings; print(settings.ONBOARDING_MODE)'], cwd=settings.BASE_DIR,
        env={**kept, **COMPANY, **values, 'DJANGO_SETTINGS_MODULE': f'config.settings.{module}'}, capture_output=True, text=True, timeout=60)


@pytest.mark.parametrize(('module', 'values', 'mode'), [
    ('production', {}, 'off'), ('production', LIVE, 'live'), ('production', {**LIVE, 'ONBOARDING_LIVE': 'no'}, 'off'), ('staging', {}, 'practice')])
def test_the_mode_of_each_server(module, values, mode):
    result = start(module, **values)
    assert result.stdout.strip() == mode, result.stderr


@pytest.mark.parametrize(('module', 'values', 'reason'), [
    ('staging', {**LIVE, 'EMAIL_REDIRECT_TO': 'tester@example.test'}, 'ONBOARDING_LIVE must not be set on staging'),
    ('production', {'ONBOARDING_LIVE': 'true'}, 'ONBOARDING_LIVE needs GOOGLE_WORKSPACE_KEY'),
    ('production', {**LIVE, 'DOCUMENTS_BUCKET': ''}, 'ONBOARDING_LIVE needs DOCUMENTS_BUCKET')])
def test_a_server_that_must_not_start(module, values, reason):
    result = start(module, **values)
    assert result.returncode != 0 and reason in result.stderr

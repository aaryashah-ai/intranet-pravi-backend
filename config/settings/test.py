"""Settings for automated tests; use an isolated PostgreSQL test database."""

import os

from .base import *  # noqa: F403

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "test-only-secret-key-not-for-deployment")  # noqa: F405
DEBUG = True
ALLOWED_HOSTS = ["testserver", "localhost", "127.0.0.1"]
DATABASES["default"]["TEST"] = {  # noqa: F405
    "NAME": os.environ.get("DB_TEST_NAME", "test_pravi_intranet"),
}
ONBOARDING_MODE = "practice"
# Published test-only keys; production settings refuse them.
PII_ENCRYPTION_KEYS = "v1:dGVzdC1vbmx5LXBpaS1lbmNyeXB0aW9uLWtleS0wMDE="
PII_BLIND_INDEX_KEY = "dGVzdC1vbmx5LWJsaW5kLWluZGV4LWhtYWMta2V5LTE="
AUDIT_HMAC_KEYS = "v1:dGVzdC1vbmx5LWF1ZGl0LWNoYWluLWhtYWMta2V5LTE="

"""Settings for automated tests; use an isolated PostgreSQL test database."""

import os

from .base import *  # noqa: F403

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "test-only-secret-key-not-for-deployment")  # noqa: F405
DEBUG = True
DEV_AUTH_ENABLED = True
ALLOWED_HOSTS = ["testserver", "localhost", "127.0.0.1"]
DATABASES["default"]["TEST"] = {  # noqa: F405
    "NAME": os.environ.get("DB_TEST_NAME", "test_pravi_intranet"),
}

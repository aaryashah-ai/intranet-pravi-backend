"""Production settings plus an optional sign-in without Google. Never use this module in production."""

import os

# Production checks its values while it loads, so they must already be here.
from .base import *  # noqa: F403
from .production import *  # noqa: F403

# Shared by the testers. The server is on the internet, so an email address alone must not be enough.
STAGING_LOGIN_CODE = os.environ.get("STAGING_LOGIN_CODE", "").strip()
if STAGING_LOGIN_CODE and len(STAGING_LOGIN_CODE) < 20:
    raise RuntimeError("STAGING_LOGIN_CODE must have at least 20 random characters.")

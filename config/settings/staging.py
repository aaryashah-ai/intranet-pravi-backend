"""Production settings plus an optional sign-in without Google. Never use this module in production."""

import os

# Production checks its values while it loads, so they must already be here.
from .base import *  # noqa: F403
from .production import *  # noqa: F403

# Shared by the testers. The server is on the internet, so an email address alone must not be enough.
STAGING_LOGIN_CODE = os.environ.get("STAGING_LOGIN_CODE", "").strip()
if STAGING_LOGIN_CODE and len(STAGING_LOGIN_CODE) < 20:
    raise RuntimeError("STAGING_LOGIN_CODE must have at least 20 random characters.")

# Staging must never make a real Google account. It practises: pop-ups show what production would do.
if os.environ.get("ONBOARDING_LIVE", "").strip():
    raise RuntimeError("ONBOARDING_LIVE must not be set on staging.")
ONBOARDING_MODE = "practice"

# Demo people have invented addresses, so email must never leave staging for the address on an account.
EMAIL_REDIRECT_TO = tuple(
    address.strip() for address in os.environ.get("EMAIL_REDIRECT_TO", "").split(",") if address.strip())
if SMTP_HOST and not EMAIL_REDIRECT_TO:  # noqa: F405
    raise RuntimeError("EMAIL_REDIRECT_TO must name the testers who receive email from staging.")
if GOOGLE_CALENDAR_REFRESH_TOKEN and not EMAIL_REDIRECT_TO:  # noqa: F405
    raise RuntimeError("EMAIL_REDIRECT_TO must name the testers who are invited to interviews from staging.")
if not all(address.count("@") == 1 for address in EMAIL_REDIRECT_TO):
    raise RuntimeError("EMAIL_REDIRECT_TO must be email addresses separated by commas.")

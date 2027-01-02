from .base import *  # noqa: F403

if not SECRET_KEY:  # noqa: F405
    raise RuntimeError("DJANGO_SECRET_KEY must be set in production.")
if not ALLOWED_HOSTS:  # noqa: F405
    raise RuntimeError("Set DJANGO_ALLOWED_HOSTS to the production host names.")

DEBUG = False
# Staging loads this file too. Anywhere else, real people would silently get no email.
if (os.environ.get("EMAIL_REDIRECT_TO", "").strip()  # noqa: F405
        and os.environ.get("DJANGO_SETTINGS_MODULE") != "config.settings.staging"):  # noqa: F405
    raise RuntimeError("EMAIL_REDIRECT_TO must not be set in production.")
# The deployment proxy must overwrite X-Forwarded-Proto before it reaches Django.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_SSL_REDIRECT = True
SECURE_HSTS_SECONDS = int(os.environ.get("DJANGO_SECURE_HSTS_SECONDS", "3600"))  # noqa: F405
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = False
# Preloading is hard to undo, so its deploy warning is turned off on purpose.
SILENCED_SYSTEM_CHECKS = ["security.W021"]

from apps.accounts.configuration import (  # noqa: E402
    validate_google_configuration, validate_microsoft_configuration,
)

validate_google_configuration()
# Microsoft is optional, but a half-finished setup must not go unnoticed.
if MICROSOFT_TENANT_ID or MICROSOFT_CLIENT_ID or MICROSOFT_CLIENT_SECRET:  # noqa: F405
    validate_microsoft_configuration()

# The development login header was removed. Refuse to start if anyone tries to bring it back here.
DEV_AUTH_ENABLED = False
if os.environ.get("DEV_AUTH_ENABLED", "").strip().lower() in {"1", "true", "yes", "on"}:  # noqa: F405
    raise RuntimeError("DEV_AUTH_ENABLED must not be set in production.")

# Encrypt database traffic and verify the server. DB_HOST must match the certificate's host name.
if not os.environ.get("DB_SSL_ROOT_CERT", "").strip():  # noqa: F405
    raise RuntimeError("DB_SSL_ROOT_CERT must be set in production.")
DATABASES["default"]["OPTIONS"] = {  # noqa: F405
    "sslmode": "verify-full",
    "sslrootcert": os.environ["DB_SSL_ROOT_CERT"].strip(),  # noqa: F405
}

from apps.assistant.configuration import validate_assistant  # noqa: E402
from apps.common.configuration import validate_delivery  # noqa: E402
from apps.common.security.keys import validate_keys  # noqa: E402

validate_keys(production=True)
validate_delivery(globals())
validate_assistant(globals(), staging=os.environ.get('DJANGO_SETTINGS_MODULE') == 'config.settings.staging')  # noqa: F405

# The switch for real accounts. Until it is set, onboarding is not visible in production.
if os.environ.get("ONBOARDING_LIVE", "").strip().lower() == "true":  # noqa: F405
    from apps.onboarding.configuration import validate_onboarding  # noqa: E402

    validate_onboarding(globals())
    ONBOARDING_MODE = "live"

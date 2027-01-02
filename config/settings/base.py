"""Settings shared by local, staging, and production environments."""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
DEBUG = False
ALLOWED_HOSTS = [host.strip() for host in os.environ.get("DJANGO_ALLOWED_HOSTS", "").split(",") if host.strip()]
CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",")
    if origin.strip()
]

INSTALLED_APPS = [
    "apps.accounts.apps.AccountsConfig",
    "django.contrib.sessions",
    "django.contrib.staticfiles",
    "apps.common.db.apps.DatabaseSchemaConfig",
    "apps.core.apps.CoreConfig",
    "apps.hrms.apps.HrmsConfig",
    "apps.onboarding.apps.OnboardingConfig",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "apps.common.middleware.request_id.RequestIdMiddleware",
    "apps.common.middleware.private_api.PrivateApiResponsesMiddleware",
    "apps.recruitment.middleware.IntakeProtectionMiddleware",
]

ROOT_URLCONF = "config.urls"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
            ]
        },
    }
]
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("DB_NAME", "pravi_intranet"),
        "USER": os.environ.get("DB_USER", "pravi"),
        "PASSWORD": os.environ.get("DB_PASSWORD", ""),
        "HOST": os.environ.get("DB_HOST", "127.0.0.1"),
        "PORT": os.environ.get("DB_PORT", "5432"),
        "CONN_MAX_AGE": int(os.environ.get("DB_CONN_MAX_AGE", "60")),
        "CONN_HEALTH_CHECKS": True,
    }
}

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"

SESSION_COOKIE_HTTPONLY = True
SESSION_ENGINE = "django.contrib.sessions.backends.db"
SESSION_COOKIE_AGE = 8 * 60 * 60
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"

# Sign-in without Google. Only config/settings/staging.py may set it; empty turns it off.
STAGING_LOGIN_CODE = ""

GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()
GOOGLE_REDIRECT_URI = os.environ.get("GOOGLE_REDIRECT_URI", "").strip()
GOOGLE_ALLOWED_DOMAINS = tuple(
    domain.strip().lower() for domain in os.environ.get("GOOGLE_ALLOWED_DOMAINS", "").split(",")
    if domain.strip()
)

# Optional sign-in with Microsoft (docs/MICROSOFT_AUTH.md). It accepts the same domains as Google.
MICROSOFT_TENANT_ID = os.environ.get("MICROSOFT_TENANT_ID", "").strip().lower()
MICROSOFT_CLIENT_ID = os.environ.get("MICROSOFT_CLIENT_ID", "").strip()
MICROSOFT_CLIENT_SECRET = os.environ.get("MICROSOFT_CLIENT_SECRET", "").strip()
MICROSOFT_REDIRECT_URI = os.environ.get("MICROSOFT_REDIRECT_URI", "").strip()

# Interview calendar: a dedicated organizer account authorized with authorize_interview_calendar.
GOOGLE_CALENDAR_CLIENT_ID = os.environ.get('GOOGLE_CALENDAR_CLIENT_ID', '').strip()
GOOGLE_CALENDAR_CLIENT_SECRET = os.environ.get('GOOGLE_CALENDAR_CLIENT_SECRET', '').strip()
GOOGLE_CALENDAR_REFRESH_TOKEN = os.environ.get('GOOGLE_CALENDAR_REFRESH_TOKEN', '').strip()
GOOGLE_CALENDAR_ORGANIZER_EMAIL = os.environ.get('GOOGLE_CALENDAR_ORGANIZER_EMAIL', '').strip().lower()
GOOGLE_CALENDAR_ID = os.environ.get('GOOGLE_CALENDAR_ID', '').strip() or 'primary'
# Zoom Server-to-Server OAuth app and one licensed host. Only needed for Zoom interviews.
ZOOM_ACCOUNT_ID = os.environ.get('ZOOM_ACCOUNT_ID', '').strip()
ZOOM_CLIENT_ID = os.environ.get('ZOOM_CLIENT_ID', '').strip()
ZOOM_CLIENT_SECRET = os.environ.get('ZOOM_CLIENT_SECRET', '').strip()
ZOOM_HOST_EMAIL = os.environ.get('ZOOM_HOST_EMAIL', '').strip()
ZOOM_MAX_CONCURRENT_MEETINGS = int(os.environ.get('ZOOM_MAX_CONCURRENT_MEETINGS', '1'))

# Email and Slack delivery (docs/MESSAGES.md). A blank host or token keeps that channel's messages waiting.
SITE_URL = os.environ.get('SITE_URL', '').strip().rstrip('/')
SMTP_HOST = os.environ.get('SMTP_HOST', '').strip()
SMTP_SECURITY = os.environ.get('SMTP_SECURITY', '').strip().lower() or 'starttls'
EMAIL_FROM = os.environ.get('EMAIL_FROM', '').strip()
# Testers who receive every email instead of the real people. Only config/settings/staging.py may set it.
EMAIL_REDIRECT_TO = ()
SLACK_BOT_TOKEN = os.environ.get('SLACK_BOT_TOKEN', '').strip()
MAILERS = {'default': {
    'BACKEND': 'django.core.mail.backends.smtp.EmailBackend',
    'OPTIONS': {
        'host': SMTP_HOST or 'localhost',
        'port': int(os.environ.get('SMTP_PORT', '').strip() or (465 if SMTP_SECURITY == 'ssl' else 587)),
        'username': os.environ.get('SMTP_USER', '').strip(),
        'password': os.environ.get('SMTP_PASSWORD', '').strip(),
        'use_tls': SMTP_SECURITY != 'ssl', 'use_ssl': SMTP_SECURITY == 'ssl', 'timeout': 15,
    },
}}

# Ask Sarthi (docs/ASSISTANT.md). A blank AI_API_KEY turns it off. Any provider with an OpenAI-compatible address works.
AI_API_KEY = os.environ.get('AI_API_KEY', '').strip()
AI_BASE_URL = os.environ.get('AI_BASE_URL', '').strip().rstrip('/') or 'https://generativelanguage.googleapis.com/v1beta/openai'
AI_MODEL = os.environ.get('AI_MODEL', '').strip() or 'gemini-3.8-flash'
# Providers may keep and read what a free key sends, so production refuses to start with one.
AI_FREE_TIER = os.environ.get('AI_FREE_TIER', 'true').lower() != 'false'
AI_QUESTIONS_PER_DAY = int(os.environ.get('AI_QUESTIONS_PER_DAY', '30'))
# What may be sent to the provider for summaries. Everything else that is private never is.
AI_SEND_RESUMES = os.environ.get('AI_SEND_RESUMES', 'false').lower() == 'true'
AI_SEND_FEEDBACK = os.environ.get('AI_SEND_FEEDBACK', 'false').lower() == 'true'
AI_SEND_CONFIDENTIAL_FEEDBACK = os.environ.get('AI_SEND_CONFIDENTIAL_FEEDBACK', 'false').lower() == 'true'

# Public recruitment intake remains disabled until bot protection and approved notice exist.
TURNSTILE_SECRET_KEY = os.environ.get('TURNSTILE_SECRET_KEY', '').strip()
TURNSTILE_ALLOWED_HOSTNAMES = tuple(host.strip().lower() for host in
    os.environ.get('TURNSTILE_ALLOWED_HOSTNAMES', '').split(',') if host.strip())
RECRUITMENT_CONSENT_VERSION = os.environ.get('RECRUITMENT_CONSENT_VERSION', '').strip()
RECRUITMENT_CONSENT_TEXT = os.environ.get('RECRUITMENT_CONSENT_TEXT', '').strip()
RECRUITMENT_INTAKE_PER_MINUTE = int(os.environ.get('RECRUITMENT_INTAKE_PER_MINUTE', '10'))
DATA_UPLOAD_MAX_MEMORY_SIZE = 6 * 1024 * 1024
DATA_UPLOAD_MAX_NUMBER_FILES = 5  # A leave request. BoundedUpload keeps the public and import uploads to one.

# From the accepted offer to an employee with access (docs/HIRE_TO_EMPLOYEE_PLAN.md, section 2).
#   off       Not visible. Production starts like this.
#   practice  Every step works with invented data, but no account, email or file leaves the server. Staging and local.
#   live      Real Google and intranet accounts. Only config/settings/production.py may set it, with ONBOARDING_LIVE=true.
ONBOARDING_MODE = 'off'
ONBOARDING_ACCOUNTS_PER_DAY = 10
# What the form says about personal data. HR and a lawyer confirm the text before live mode.
ONBOARDING_NOTICE_VERSION = os.environ.get('ONBOARDING_NOTICE_VERSION', '').strip()
ONBOARDING_NOTICE_TEXT = os.environ.get('ONBOARDING_NOTICE_TEXT', '').strip()
# Google Workspace accounts: the key file of the service account as base64, and the unit in which new people are created.
# GOOGLE_WORKSPACE_ADMIN is only needed when the service account has no Google admin role of its own.
GOOGLE_WORKSPACE_KEY = os.environ.get('GOOGLE_WORKSPACE_KEY', '').strip()
GOOGLE_WORKSPACE_ADMIN = os.environ.get('GOOGLE_WORKSPACE_ADMIN', '').strip()
GOOGLE_WORKSPACE_DOMAIN = os.environ.get('GOOGLE_WORKSPACE_DOMAIN', '').strip().lower()
GOOGLE_WORKSPACE_UNIT = os.environ.get('GOOGLE_WORKSPACE_UNIT', '').strip()
# Documents of new joiners in S3. The first key may save and read, the second one is for the nightly job that deletes.
DOCUMENTS_BUCKET = os.environ.get('DOCUMENTS_BUCKET', '').strip()
DOCUMENTS_REGION = os.environ.get('DOCUMENTS_REGION', '').strip() or 'ap-south-1'
DOCUMENTS_KEY_ID = os.environ.get('DOCUMENTS_KEY_ID', '').strip()
DOCUMENTS_KEY_SECRET = os.environ.get('DOCUMENTS_KEY_SECRET', '').strip()
DOCUMENTS_CLEANUP_KEY_ID = os.environ.get('DOCUMENTS_CLEANUP_KEY_ID', '').strip()
DOCUMENTS_CLEANUP_KEY_SECRET = os.environ.get('DOCUMENTS_CLEANUP_KEY_SECRET', '').strip()

# Data protection keys (docs/DATA_PROTECTION.md). The first version in each list is used for new writes.
PII_ENCRYPTION_KEYS = os.environ.get('PII_ENCRYPTION_KEYS', '').strip()
AUDIT_HMAC_KEYS = os.environ.get('AUDIT_HMAC_KEYS', '').strip()
PII_BLIND_INDEX_KEY = os.environ.get('PII_BLIND_INDEX_KEY', '').strip()
# Delivered and abandoned message text is removed after these periods by redact_outbox.
OUTBOX_SENT_RETENTION_DAYS = int(os.environ.get('OUTBOX_SENT_RETENTION_DAYS', '30'))
OUTBOX_FAILED_RETENTION_DAYS = int(os.environ.get('OUTBOX_FAILED_RETENTION_DAYS', '90'))
# Keep false until HR and legal approve automatic candidate anonymization.
CANDIDATE_ANONYMIZATION_APPROVED = os.environ.get('CANDIDATE_ANONYMIZATION_APPROVED', 'false').lower() == 'true'

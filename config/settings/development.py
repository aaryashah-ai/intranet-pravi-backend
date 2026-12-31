from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

from .base import *  # noqa: E402,F403

DEBUG = os.environ.get("DJANGO_DEBUG", "true").lower() == "true"  # noqa: F405
if not SECRET_KEY:  # noqa: F405
    raise RuntimeError("Set DJANGO_SECRET_KEY. Copy .env.example to .env and provide a local value.")
if not ALLOWED_HOSTS:  # noqa: F405
    ALLOWED_HOSTS = ["localhost", "127.0.0.1"]  # noqa: F405

# Onboarding shows what production would do. Real accounts are never made from a developer's computer.
ONBOARDING_MODE = "practice"

# Published keys for local data only, so a fresh checkout starts. Production refuses them.
PII_ENCRYPTION_KEYS = PII_ENCRYPTION_KEYS or "v1:bG9jYWwtb25seS1waWktZW5jcnlwdGlvbi1rZXktMDE="  # noqa: F405
PII_BLIND_INDEX_KEY = PII_BLIND_INDEX_KEY or "bG9jYWwtb25seS1ibGluZC1pbmRleC1obWFjLWtleTE="  # noqa: F405
AUDIT_HMAC_KEYS = AUDIT_HMAC_KEYS or "v1:bG9jYWwtb25seS1hdWRpdC1jaGFpbi1obWFjLWtleTE="  # noqa: F405

from apps.common.security.keys import validate_keys  # noqa: E402

validate_keys()

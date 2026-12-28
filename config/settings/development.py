from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

from .base import *  # noqa: E402,F403

DEBUG = os.environ.get("DJANGO_DEBUG", "true").lower() == "true"  # noqa: F405
DEV_AUTH_ENABLED = DEBUG and os.environ.get("DEV_AUTH_ENABLED", "false").lower() == "true"
if not SECRET_KEY:  # noqa: F405
    raise RuntimeError("Set DJANGO_SECRET_KEY. Copy .env.example to .env and provide a local value.")
if not ALLOWED_HOSTS:  # noqa: F405
    ALLOWED_HOSTS = ["localhost", "127.0.0.1"]  # noqa: F405

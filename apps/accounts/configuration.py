"""Fail closed until Google Workspace settings are supplied."""

import re
from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


def validate_google_configuration() -> None:
    if not settings.GOOGLE_CLIENT_ID or not settings.GOOGLE_CLIENT_SECRET:
        raise ImproperlyConfigured("Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET")
    domains = settings.GOOGLE_ALLOWED_DOMAINS
    if not domains or any(
        domain in {"gmail.com", "googlemail.com"}
        or not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?\.[a-z]{2,}", domain)
        for domain in domains
    ):
        raise ImproperlyConfigured("Set exact company Workspace domains in GOOGLE_ALLOWED_DOMAINS")
    uri = urlsplit(settings.GOOGLE_REDIRECT_URI)
    local_http = settings.DEBUG and uri.scheme == "http" and uri.hostname in {"localhost", "127.0.0.1"}
    if (not uri.netloc or (uri.scheme != "https" and not local_http)
            or uri.username or uri.password or uri.query or uri.fragment
            or uri.path != "/accounts/google/callback/"):
        raise ImproperlyConfigured("Set GOOGLE_REDIRECT_URI to the exact HTTPS callback URL")

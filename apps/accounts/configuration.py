"""Fail closed until the settings of each sign-in provider are supplied."""

import re
from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


def _check_redirect_uri(name: str, path: str) -> None:
    uri = urlsplit(getattr(settings, name))
    local_http = settings.DEBUG and uri.scheme == "http" and uri.hostname in {"localhost", "127.0.0.1"}
    if (not uri.netloc or (uri.scheme != "https" and not local_http)
            or uri.username or uri.password or uri.query or uri.fragment
            or uri.path != path):
        raise ImproperlyConfigured(f"Set {name} to the exact HTTPS callback URL")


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
    _check_redirect_uri("GOOGLE_REDIRECT_URI", "/accounts/google/callback/")


def validate_microsoft_configuration() -> None:
    if not settings.MICROSOFT_CLIENT_ID or not settings.MICROSOFT_CLIENT_SECRET:
        raise ImproperlyConfigured("Set MICROSOFT_CLIENT_ID and MICROSOFT_CLIENT_SECRET")
    # Shared values such as "common" would accept every Microsoft account in the world.
    if not re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", settings.MICROSOFT_TENANT_ID):
        raise ImproperlyConfigured("Set MICROSOFT_TENANT_ID to the company's directory (tenant) ID")
    _check_redirect_uri("MICROSOFT_REDIRECT_URI", "/accounts/microsoft/callback/")

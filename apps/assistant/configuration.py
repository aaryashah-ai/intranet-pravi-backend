"""Startup checks for the assistant."""
from urllib.parse import urlsplit


def validate_assistant(values, *, staging):
    if not values['AI_API_KEY']:
        return
    address = urlsplit(values['AI_BASE_URL'])
    if address.scheme != 'https' or not address.hostname:
        raise RuntimeError('AI_BASE_URL must be an https address.')
    if values['AI_FREE_TIER'] and not staging:
        raise RuntimeError('AI_FREE_TIER must be false in production: a free key may let the provider read what people ask.')

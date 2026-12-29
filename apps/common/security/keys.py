"""Parse and validate data-protection keys supplied through settings."""
import base64
import binascii
import re

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

KEY_BYTES = 32
# Published development keys start with these words, so production can recognize and refuse them.
PUBLISHED_PREFIXES = (b'local-only', b'test-only')


def decode_key(value, name):
    try:
        key = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ImproperlyConfigured(f'{name} must be base64') from exc
    if len(key) != KEY_BYTES:
        raise ImproperlyConfigured(f'{name} must decode to exactly {KEY_BYTES} bytes')
    return key


def key_ring(name):
    """Return {version: key}. The first listed version is active; later ones stay readable."""
    ring = {}
    for item in filter(None, (part.strip() for part in getattr(settings, name, '').split(','))):
        version, separator, value = item.partition(':')
        if not separator or not re.fullmatch(r'v[1-9][0-9]*', version) or version in ring:
            raise ImproperlyConfigured(f'{name} must look like v2:<base64>,v1:<base64> with unique versions')
        ring[version] = decode_key(value, name)
    if not ring:
        raise ImproperlyConfigured(f'Set {name}. See docs/DATA_PROTECTION.md')
    return ring


def blind_index_key():
    if not getattr(settings, 'PII_BLIND_INDEX_KEY', ''):
        raise ImproperlyConfigured('Set PII_BLIND_INDEX_KEY. See docs/DATA_PROTECTION.md')
    return decode_key(settings.PII_BLIND_INDEX_KEY, 'PII_BLIND_INDEX_KEY')


def validate_keys(*, production=False):
    """Fail at startup rather than on the first write. Error text never contains key material."""
    keys = [*key_ring('PII_ENCRYPTION_KEYS').values(), *key_ring('AUDIT_HMAC_KEYS').values(), blind_index_key()]
    if len(set(keys)) != len(keys):
        raise ImproperlyConfigured('Every data-protection key must be different')
    if production and any(key.startswith(PUBLISHED_PREFIXES) for key in keys):
        raise ImproperlyConfigured('Published development keys cannot be used in production')

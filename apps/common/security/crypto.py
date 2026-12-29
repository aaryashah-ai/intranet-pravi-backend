"""AES-256-GCM encryption and keyed lookup hashes.

Each value is bound to its table, column and row, so ciphertext copied elsewhere fails to decrypt.
"""
import base64
import hashlib
import hmac
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .keys import blind_index_key, key_ring

NONCE_BYTES = 12


class DecryptionError(Exception):
    """Stored ciphertext is damaged, moved, or encrypted with an unavailable key."""


def active_version():
    return next(iter(key_ring('PII_ENCRYPTION_KEYS')))


def _context(table, column, row_id):
    return f'{table}|{column}|{row_id}'.encode()


def encrypt_bytes(value, *, table, column, row_id):
    version, key = next(iter(key_ring('PII_ENCRYPTION_KEYS').items()))
    nonce = os.urandom(NONCE_BYTES)
    return version.encode() + b':' + nonce + AESGCM(key).encrypt(nonce, value, _context(table, column, row_id))


def decrypt_bytes(token, *, table, column, row_id):
    version, _, sealed = bytes(token).partition(b':')
    key = key_ring('PII_ENCRYPTION_KEYS').get(version.decode('ascii', 'replace'))
    try:
        if key is None or len(sealed) <= NONCE_BYTES:
            raise InvalidTag
        return AESGCM(key).decrypt(sealed[:NONCE_BYTES], sealed[NONCE_BYTES:], _context(table, column, row_id))
    except InvalidTag as exc:
        raise DecryptionError(f'Cannot decrypt {table}.{column} for row {row_id}') from exc


def encrypt(value, *, table, column, row_id):
    version, _, sealed = encrypt_bytes(value.encode(), table=table, column=column, row_id=row_id).partition(b':')
    return f'{version.decode()}:{base64.b64encode(sealed).decode()}'


def decrypt(token, *, table, column, row_id):
    version, _, sealed = token.partition(':')
    try:
        raw = version.encode() + b':' + base64.b64decode(sealed, validate=True)
    except ValueError as exc:
        raise DecryptionError(f'Cannot decrypt {table}.{column} for row {row_id}') from exc
    return decrypt_bytes(raw, table=table, column=column, row_id=row_id).decode()


def blind_index(value, *, field):
    """Equality-only lookup hash. The field name stops hashes matching across different columns."""
    message = f'{field}|{value.strip().lower()}'.encode()
    return hmac.new(blind_index_key(), message, hashlib.sha256).hexdigest()

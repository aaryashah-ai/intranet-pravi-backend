"""Verify incoming webhooks. Always pass the raw request body, before any JSON parsing."""
import hashlib
import hmac
import time

MAX_AGE_SECONDS = 5 * 60


def valid_timestamped_signature(*, secret, timestamp, body, signature, now=None):
    """Check a Slack or Zoom webhook. Both sign v0:{timestamp}:{raw body} with HMAC-SHA256.

    Slack sends X-Slack-Signature and X-Slack-Request-Timestamp; Zoom sends x-zm-signature and
    x-zm-request-timestamp. The caller must also ignore event IDs it has already processed.
    """
    if not secret or not timestamp or not signature or not (timestamp.isascii() and timestamp.isdigit()):
        return False
    if abs((time.time() if now is None else now) - int(timestamp)) > MAX_AGE_SECONDS:
        return False
    expected = 'v0=' + hmac.new(secret.encode(), b'v0:' + timestamp.encode() + b':' + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.encode(), signature.encode())


def valid_channel_token(received, expected):
    """Check Google Calendar's X-Goog-Channel-Token. Google does not sign these messages."""
    return bool(received and expected) and hmac.compare_digest(received.encode(), expected.encode())


def token_hash(token):
    """Store this instead of a random API key or one-time token. Not suitable for passwords."""
    return hashlib.sha256(token.encode()).hexdigest()

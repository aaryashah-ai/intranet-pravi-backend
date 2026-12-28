import hashlib
import hmac
from datetime import timedelta

import requests
from django.conf import settings
from django.utils import timezone
from ninja.errors import HttpError

from apps.recruitment.queries import protection as queries


def configuration():
    if (not settings.RECRUITMENT_CONSENT_VERSION or not settings.RECRUITMENT_CONSENT_TEXT
            or not settings.TURNSTILE_SECRET_KEY or not settings.TURNSTILE_ALLOWED_HOSTNAMES):
        raise HttpError(503, 'Public applications are not configured')


def rate_limit(request):
    # REMOTE_ADDR must be normalized by a trusted deployment proxy. Never trust user headers.
    peer = request.META.get('REMOTE_ADDR', 'unknown')
    key = hmac.new(settings.SECRET_KEY.encode(), peer.encode(), hashlib.sha256).hexdigest()
    window = timezone.now().replace(second=0, microsecond=0)
    row = queries.take_rate_slot(key, window, settings.RECRUITMENT_INTAKE_PER_MINUTE)
    if row is None:
        raise HttpError(429, 'Too many applications; try again in a minute')


def verify_bot(token):
    configuration()
    try:
        response = requests.post('https://challenges.cloudflare.com/turnstile/v0/siteverify',
                                 data={'secret': settings.TURNSTILE_SECRET_KEY, 'response': token}, timeout=5)
        response.raise_for_status()
        result = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise HttpError(503, 'Bot verification is temporarily unavailable') from exc
    if (not isinstance(result, dict) or result.get('success') is not True
            or result.get('hostname') not in settings.TURNSTILE_ALLOWED_HOSTNAMES
            or result.get('action') != 'recruitment_apply'):
        raise HttpError(400, 'Bot verification failed')
    # Provider verification may be eventually consistent. Local uniqueness also blocks replay.
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    if not queries.reserve_token(token_hash, timezone.now() + timedelta(minutes=10)):
        raise HttpError(400, 'Bot verification failed; obtain a new token')

"""Workspace sign-in binds an existing account to a permanent Google subject."""

import base64
import hashlib
import hmac
import secrets
from urllib.parse import urlencode

from django.conf import settings
from django.db import IntegrityError, transaction

from apps.accounts import queries
from apps.accounts.google import LoginError
from apps.common.db.locks import lock_audit_chain
from apps.common.services.audit import record_event


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def start_login(request) -> str:
    state, binding, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(4))
    request.session["google_oauth_binding"] = binding
    queries.save_attempt(state_hash=digest(state), binding_hash=digest(binding),
                         nonce=nonce, verifier=verifier)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
        "client_id": settings.GOOGLE_CLIENT_ID, "redirect_uri": settings.GOOGLE_REDIRECT_URI,
        "response_type": "code", "scope": "openid email", "state": state, "nonce": nonce,
        "hd": settings.GOOGLE_ALLOWED_DOMAINS[0], "prompt": "select_account",
        "code_challenge": challenge, "code_challenge_method": "S256",
    })


def consume_login(request) -> dict:
    state = request.GET.get("state", "")
    binding = request.session.pop("google_oauth_binding", "")
    if not state or not binding or len(state) > 128 or not state.isascii():
        raise LoginError("invalid_login_state", 400)
    attempt = queries.consume_attempt(state_hash=digest(state), binding_hash=digest(binding))
    if attempt is None:
        raise LoginError("invalid_login_state", 400)
    return attempt


def resolve_account(claims: dict):
    # The caller only supplies verified Google claims, never a client-posted identity.
    try:
        with transaction.atomic():
            lock_audit_chain()
            account = queries.lock_active_account(claims["email"].strip().lower())
            if account is None:
                raise LoginError("account_not_authorized")
            identity = queries.find_identity(user_id=account["id"])
            if identity is not None and identity["subject"] != claims["sub"]:
                raise LoginError("account_not_authorized")
            if identity is None:
                queries.bind_identity(user_id=account["id"], subject=claims["sub"], hosted_domain=claims["hd"])
                record_event(actor_id=account["id"], action="google_identity.linked", entity="users",
                             entity_id=account["id"], old_value={}, new_value={"provider": "google"})
            record_event(actor_id=account["id"], action="session.login", entity="users",
                         entity_id=account["id"], old_value={}, new_value={"provider": "google"})
            return account["id"]
    except IntegrityError as exc:
        # The Google subject is already bound elsewhere; never reassign it by email.
        raise LoginError("account_not_authorized") from exc


@transaction.atomic
def resolve_staging_account(*, email: str, code: str):
    """Staging only: accept an existing account and the shared code instead of a Google identity."""
    if not hmac.compare_digest(code.encode(), settings.STAGING_LOGIN_CODE.encode()):
        raise LoginError("staging_login_failed")
    lock_audit_chain()
    account = queries.lock_active_account(email.strip().lower())
    if account is None:
        raise LoginError("staging_login_failed")
    record_event(actor_id=account["id"], action="session.login", entity="users",
                 entity_id=account["id"], old_value={}, new_value={"provider": "staging_code"})
    return account["id"]

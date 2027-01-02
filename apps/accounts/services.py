"""Company sign-in binds an existing account to a permanent Google or Microsoft subject."""

import base64
import hashlib
import hmac
import secrets
from functools import partial
from urllib.parse import urlencode

from django.conf import settings
from django.db import IntegrityError, transaction

from apps.accounts import queries
from apps.accounts.google import LoginError
from apps.accounts.microsoft import AUTHORITY
from apps.common.db.locks import lock_audit_chain
from apps.common.services.audit import record_event


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _start_attempt(request, provider: str) -> dict:
    """The address parameters that are the same for both providers."""
    state, binding, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(4))
    # Each provider has its own binding, so an attempt at one can never be finished at the other.
    request.session[f"{provider}_oauth_binding"] = binding
    queries.save_attempt(state_hash=digest(state), binding_hash=digest(binding),
                         nonce=nonce, verifier=verifier)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    return {"response_type": "code", "state": state, "nonce": nonce, "prompt": "select_account",
            "code_challenge": challenge, "code_challenge_method": "S256"}


def start_login(request) -> str:
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
        "client_id": settings.GOOGLE_CLIENT_ID, "redirect_uri": settings.GOOGLE_REDIRECT_URI,
        "scope": "openid email", "hd": settings.GOOGLE_ALLOWED_DOMAINS[0], **_start_attempt(request, "google"),
    })


def start_microsoft_login(request) -> str:
    # "profile" is what makes Microsoft send the permanent ID and the sign-in name.
    return f"{AUTHORITY}/{settings.MICROSOFT_TENANT_ID}/oauth2/v2.0/authorize?" + urlencode({
        "client_id": settings.MICROSOFT_CLIENT_ID, "redirect_uri": settings.MICROSOFT_REDIRECT_URI,
        "scope": "openid profile", "response_mode": "query", **_start_attempt(request, "microsoft"),
    })


def consume_login(request, provider: str = "google") -> dict:
    state = request.GET.get("state", "")
    binding = request.session.pop(f"{provider}_oauth_binding", "")
    if not state or not binding or len(state) > 128 or not state.isascii():
        raise LoginError("invalid_login_state", 400)
    attempt = queries.consume_attempt(state_hash=digest(state), binding_hash=digest(binding))
    if attempt is None:
        raise LoginError("invalid_login_state", 400)
    return attempt


def resolve_account(claims: dict):
    return _sign_in("google", email=claims["email"], subject=claims["sub"], find=queries.find_identity,
                    bind=partial(queries.bind_identity, hosted_domain=claims["hd"]))


def resolve_microsoft_account(claims: dict):
    return _sign_in("microsoft", email=claims["preferred_username"], subject=claims["oid"],
                    find=queries.find_microsoft_identity,
                    bind=partial(queries.bind_microsoft_identity, tenant_id=claims["tid"]))


def _sign_in(provider: str, *, email: str, subject: str, find, bind):
    # The caller only supplies verified claims, never a client-posted identity.
    try:
        with transaction.atomic():
            lock_audit_chain()
            account = queries.lock_active_account(email.strip().lower())
            if account is None:
                raise LoginError("account_not_authorized")
            identity = find(user_id=account["id"])
            if identity is not None and identity["subject"] != subject:
                raise LoginError("account_not_authorized")
            if identity is None:
                bind(user_id=account["id"], subject=subject)
                record_event(actor_id=account["id"], action=f"{provider}_identity.linked", entity="users",
                             entity_id=account["id"], old_value={}, new_value={"provider": provider})
            record_event(actor_id=account["id"], action="session.login", entity="users",
                         entity_id=account["id"], old_value={}, new_value={"provider": provider})
            return account["id"]
    except IntegrityError as exc:
        # The subject is already bound elsewhere; never reassign it by email.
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

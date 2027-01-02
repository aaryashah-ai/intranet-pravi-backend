"""Microsoft authorization-code exchange and ID-token verification, for the company's own tenant only."""

import secrets
from functools import lru_cache

import jwt
import requests
from django.conf import settings

from apps.accounts.google import LoginError

AUTHORITY = "https://login.microsoftonline.com"


@lru_cache(maxsize=2)
def signing_keys(tenant_id: str) -> jwt.PyJWKClient:
    # Kept between logins. It loads the keys again when they are old, or when a token names a new one.
    return jwt.PyJWKClient(f"{AUTHORITY}/{tenant_id}/discovery/v2.0/keys", timeout=10)


def exchange_and_verify(*, code: str, verifier: str, nonce: str) -> dict:
    tenant = settings.MICROSOFT_TENANT_ID
    try:
        response = requests.post(
            f"{AUTHORITY}/{tenant}/oauth2/v2.0/token",
            data={"grant_type": "authorization_code", "code": code, "scope": "openid profile",
                  "client_id": settings.MICROSOFT_CLIENT_ID,
                  "client_secret": settings.MICROSOFT_CLIENT_SECRET,
                  "redirect_uri": settings.MICROSOFT_REDIRECT_URI, "code_verifier": verifier},
            timeout=10,
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError("Invalid token response")
        token = payload.get("id_token")
        if not isinstance(token, str) or not token:
            raise ValueError("Missing ID token")
        claims = jwt.decode(
            token, signing_keys(tenant).get_signing_key_from_jwt(token).key, algorithms=["RS256"],
            audience=settings.MICROSOFT_CLIENT_ID, issuer=f"{AUTHORITY}/{tenant}/v2.0",
            options={"require": ["exp", "iat", "aud", "iss"]},
        )
    except (requests.RequestException, jwt.PyJWKClientConnectionError) as exc:
        raise LoginError("microsoft_unavailable", 502) from exc
    except (ValueError, TypeError, KeyError, jwt.PyJWTError) as exc:
        raise LoginError("invalid_microsoft_response") from exc
    validate_claims(claims, nonce=nonce)
    return claims


def validate_claims(claims: dict, *, nonce: str) -> None:
    """Only call on claims from a verified ID token."""
    if (claims.get("aud") != settings.MICROSOFT_CLIENT_ID
            or claims.get("tid") != settings.MICROSOFT_TENANT_ID
            or not isinstance(claims.get("nonce"), str)
            or not secrets.compare_digest(claims["nonce"].encode(), nonce.encode())
            or not isinstance(claims.get("oid"), str) or not claims["oid"]
            or len(claims["oid"]) > 255):
        raise LoginError("invalid_microsoft_identity")
    # Guests of the tenant sign in somewhere else, so the company does not control their address.
    if claims.get("idp", claims["iss"]) != claims["iss"]:
        raise LoginError("company_account_required")
    # The sign-in name, not the "email" claim: Microsoft does not check that one. The name can only use a domain
    # that the tenant has proven to own.
    name = claims.get("preferred_username")
    if (not isinstance(name, str) or name.count("@") != 1
            or name.rsplit("@", 1)[1].lower() not in settings.GOOGLE_ALLOWED_DOMAINS):
        raise LoginError("company_account_required")

"""Google authorization-code exchange and ID-token verification via Google's library."""

import secrets
from dataclasses import dataclass

import requests
from django.conf import settings
from google.auth import exceptions as google_exceptions
from google.auth.transport.requests import Request
from google.oauth2 import id_token


@dataclass
class LoginError(Exception):
    code: str
    status: int = 403


class BoundedRequest(Request):
    def __call__(self, *args, **kwargs):
        kwargs["timeout"] = 10
        return super().__call__(*args, **kwargs)


def exchange_and_verify(*, code: str, verifier: str, nonce: str) -> dict:
    try:
        response = requests.post(
            "https://oauth2.googleapis.com/token",
            data={"grant_type": "authorization_code", "code": code,
                  "client_id": settings.GOOGLE_CLIENT_ID,
                  "client_secret": settings.GOOGLE_CLIENT_SECRET,
                  "redirect_uri": settings.GOOGLE_REDIRECT_URI, "code_verifier": verifier},
            timeout=10,
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError("Invalid token response")
        token = payload.get("id_token")
        if not isinstance(token, str) or not token:
            raise ValueError("Missing ID token")
        # Validates signature, expiry, issued-at, audience and Google issuer.
        with requests.Session() as session:
            claims = id_token.verify_oauth2_token(
                token, BoundedRequest(session=session), audience=settings.GOOGLE_CLIENT_ID,
            )
    except (requests.RequestException, google_exceptions.TransportError) as exc:
        raise LoginError("google_unavailable", 502) from exc
    except (ValueError, TypeError, KeyError, google_exceptions.GoogleAuthError) as exc:
        raise LoginError("invalid_google_response") from exc
    validate_claims(claims, nonce=nonce)
    return claims


def validate_claims(claims: dict, *, nonce: str) -> None:
    """Only call on claims returned by the verified ID-token library."""
    if (claims.get("iss") not in {"https://accounts.google.com", "accounts.google.com"}
            or claims.get("aud") != settings.GOOGLE_CLIENT_ID
            or claims.get("azp", settings.GOOGLE_CLIENT_ID) != settings.GOOGLE_CLIENT_ID
            or not isinstance(claims.get("nonce"), str)
            or not secrets.compare_digest(claims["nonce"], nonce)
            or claims.get("email_verified") is not True
            or not isinstance(claims.get("sub"), str) or not claims["sub"]
            or len(claims["sub"]) > 255):
        raise LoginError("invalid_google_identity")
    email = claims.get("email")
    domain = claims.get("hd")
    if (not isinstance(email, str) or email.count("@") != 1
            or domain not in settings.GOOGLE_ALLOWED_DOMAINS
            or email.rsplit("@", 1)[1].lower() not in settings.GOOGLE_ALLOWED_DOMAINS):
        raise LoginError("company_account_required")

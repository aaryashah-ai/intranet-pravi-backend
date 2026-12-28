"""Exercise Google's real signature/expiry/audience verifier using test-generated keys."""

import json
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from google.auth import crypt, jwt

from apps.accounts import google


@pytest.fixture(scope="module")
def test_key():
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                      serialization.NoEncryption())
    public_pem = private.public_key().public_bytes(serialization.Encoding.PEM,
                                                  serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    return crypt.RSASigner.from_string(private_pem, key_id="test-key"), public_pem


@pytest.mark.parametrize("case", ["valid", "expired", "wrong_audience", "wrong_issuer", "wrong_signature"])
def test_real_google_verifier_checks_token_claims_and_signature(settings, monkeypatch, test_key, case):
    settings.GOOGLE_CLIENT_ID = "test-client"
    settings.GOOGLE_CLIENT_SECRET = "test-secret"
    settings.GOOGLE_ALLOWED_DOMAINS = ("example.test",)
    settings.GOOGLE_REDIRECT_URI = "https://intranet.example.test/accounts/google/callback/"
    now = int(time.time())
    claims = {"iss": "https://accounts.google.com", "aud": "test-client", "sub": "test-person",
              "email": "person@example.test", "email_verified": True, "hd": "example.test",
              "nonce": "test-nonce", "iat": now - 3600, "exp": now + 300}
    if case == "expired":
        claims["exp"] = now - 60
    elif case == "wrong_audience":
        claims["aud"] = "other-client"
    elif case == "wrong_issuer":
        claims["iss"] = "https://untrusted.test"
    signer, public_pem = test_key
    token = jwt.encode(signer, claims).decode()
    if case == "wrong_signature":
        # Alter the signature of our own test token; no real Google token is used.
        head, payload, signature = token.split(".")
        signature = ("A" if signature[0] != "A" else "B") + signature[1:]
        token = ".".join((head, payload, signature))
    response = Mock()
    response.json.return_value = {"id_token": token}
    monkeypatch.setattr(google.requests, "post", Mock(return_value=response))

    def certificate_request(self, *args, **kwargs):
        assert kwargs["timeout"] == 10
        return SimpleNamespace(status=200, data=json.dumps({"test-key": public_pem}).encode())

    monkeypatch.setattr(google.Request, "__call__", certificate_request)
    if case == "valid":
        result = google.exchange_and_verify(code="test-code", verifier="test-verifier", nonce="test-nonce")
        assert result["sub"] == "test-person"
    else:
        with pytest.raises(google.LoginError):
            google.exchange_and_verify(code="test-code", verifier="test-verifier", nonce="test-nonce")

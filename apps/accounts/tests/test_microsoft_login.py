"""Microsoft sign-in. Only the network is replaced: tokens are really signed, with a key made for the test."""

import base64
import hashlib
import os
import subprocess
import sys
import time
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import jwt
import pytest
import requests
from cryptography.hazmat.primitives.asymmetric import rsa
from django.test import Client

from apps.accounts import microsoft
from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.tests.test_account_services import insert_target

TENANT = "11111111-2222-3333-4444-555555555555"
OTHER_TENANT = "99999999-2222-3333-4444-555555555555"
CLIENT_ID = "test-microsoft-client"
ISSUER = f"https://login.microsoftonline.com/{TENANT}/v2.0"
pytestmark = pytest.mark.django_db


@pytest.fixture(scope="module")
def key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(autouse=True)
def microsoft_settings(settings):
    settings.DEBUG = True
    settings.GOOGLE_CLIENT_ID = settings.GOOGLE_CLIENT_SECRET = "test-google"
    settings.GOOGLE_REDIRECT_URI = "http://localhost:3000/accounts/google/callback/"
    settings.GOOGLE_ALLOWED_DOMAINS = ("example.test",)
    settings.MICROSOFT_TENANT_ID = TENANT
    settings.MICROSOFT_CLIENT_ID = CLIENT_ID
    settings.MICROSOFT_CLIENT_SECRET = "test-only-secret"
    settings.MICROSOFT_REDIRECT_URI = "http://localhost:3000/accounts/microsoft/callback/"


@pytest.fixture
def account():
    return insert_target()


def begin(client, provider="microsoft"):
    response = client.get(f"/accounts/{provider}/login/")
    assert response.status_code == 302
    return {name: values[0] for name, values in parse_qs(urlsplit(response["Location"]).query).items()}


def stub_microsoft(monkeypatch, key, params, account, *, sign_with=None, algorithm="RS256", remove=(), **updates):
    now = int(time.time())
    claims = {"iss": ISSUER, "aud": CLIENT_ID, "tid": TENANT, "oid": "permanent-object-id", "sub": "pairwise",
              "preferred_username": f"{account}@Example.test", "nonce": params["nonce"],
              "iat": now, "nbf": now, "exp": now + 300, **updates}
    for name in remove:
        del claims[name]
    token = jwt.encode(claims, sign_with or key, algorithm=algorithm, headers={"kid": "test"})
    response = Mock()
    response.json.return_value = {"id_token": token, "access_token": "never-store-this"}
    post = Mock(return_value=response)
    keys = SimpleNamespace(get_signing_key_from_jwt=lambda token: SimpleNamespace(key=key.public_key()))
    monkeypatch.setattr(microsoft.requests, "post", post)
    monkeypatch.setattr(microsoft, "signing_keys", Mock(return_value=keys))
    return post


def finish(client, params, **extra):
    return client.get("/accounts/microsoft/callback/", {"state": params["state"], "code": "code", **extra})


def refused(client, response, error):
    assert (response.status_code, response["Location"]) == (302, f"/login?error={error}")
    assert "no-store" in response["Cache-Control"]
    assert "user_id" not in client.session
    return True


def test_login_binds_the_permanent_id_and_keeps_tokens_out_of_the_session(client, account, monkeypatch, key):
    start = client.get("/accounts/microsoft/login/")["Location"]
    assert start.startswith(f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/authorize?")
    params = begin(client)
    old_key = client.session.session_key
    post = stub_microsoft(monkeypatch, key, params, account)
    response = finish(client, params, next="https://evil.test")
    assert (response.status_code, response["Location"]) == (302, "/")
    assert response["Referrer-Policy"] == "no-referrer"
    assert client.session.session_key != old_key
    assert not {"access_token", "id_token"} & set(client.session.keys())
    assert client.get("/api/v1/me/").json()["id"] == str(account)
    assert fetch_one("SELECT subject, tenant_id FROM microsoft_identities WHERE user_id = %s", (account,)) == {
        "subject": "permanent-object-id", "tenant_id": TENANT}
    data = post.call_args.kwargs["data"]
    assert params["code_challenge"] == base64.urlsafe_b64encode(
        hashlib.sha256(data["code_verifier"].encode()).digest()).rstrip(b"=").decode()
    assert (params["code_challenge_method"], params["scope"]) == ("S256", "openid profile")
    assert post.call_args.args == (f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/token",)
    assert {row["action"] for row in fetch_all("SELECT action FROM audit_events")} == {
        "microsoft_identity.linked", "session.login"}


def test_second_login_uses_the_same_identity(client, account, monkeypatch, key):
    for _ in range(2):
        params = begin(client)
        stub_microsoft(monkeypatch, key, params, account)
        assert finish(client, params)["Location"] == "/"
    assert fetch_one("SELECT COUNT(*) AS n FROM microsoft_identities")["n"] == 1


@pytest.mark.parametrize("change,error", [
    ({"exp": 1}, "invalid_microsoft_response"),
    ({"aud": "another-client"}, "invalid_microsoft_response"),
    ({"iss": f"https://login.microsoftonline.com/{OTHER_TENANT}/v2.0"}, "invalid_microsoft_response"),
    ({"remove": ("exp",)}, "invalid_microsoft_response"),
    ({"tid": OTHER_TENANT}, "invalid_microsoft_identity"),
    ({"nonce": "wrong"}, "invalid_microsoft_identity"),
    ({"nonce": "पासवर्ड"}, "invalid_microsoft_identity"),
    ({"remove": ("nonce",)}, "invalid_microsoft_identity"),
    ({"remove": ("oid",)}, "invalid_microsoft_identity"),
    ({"oid": ""}, "invalid_microsoft_identity"),
    ({"idp": "live.com"}, "company_account_required"),
    ({"idp": f"https://sts.windows.net/{OTHER_TENANT}/"}, "company_account_required"),
    ({"preferred_username": "person@outlook.com"}, "company_account_required"),
    ({"preferred_username": "person@sub.example.test"}, "company_account_required"),
    ({"remove": ("preferred_username",)}, "company_account_required"),
    ({"preferred_username": "not-added@example.test"}, "account_not_authorized"),
])
def test_other_identities_are_refused(client, account, monkeypatch, key, change, error):
    params = begin(client)
    stub_microsoft(monkeypatch, key, params, account, **change)
    assert refused(client, finish(client, params), error)
    assert fetch_one("SELECT COUNT(*) AS n FROM microsoft_identities")["n"] == 0


def test_the_unchecked_email_claim_is_never_used(client, account, monkeypatch, key):
    params = begin(client)
    stub_microsoft(monkeypatch, key, params, account, preferred_username="attacker@outlook.com",
                   email=f"{account}@example.test")
    assert refused(client, finish(client, params), "company_account_required")


def test_a_token_signed_by_someone_else_is_refused(client, account, monkeypatch, key):
    params = begin(client)
    stranger = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    stub_microsoft(monkeypatch, key, params, account, sign_with=stranger)
    assert refused(client, finish(client, params), "invalid_microsoft_response")
    params = begin(client)
    stub_microsoft(monkeypatch, key, params, account, sign_with="x" * 32, algorithm="HS256")
    assert refused(client, finish(client, params), "invalid_microsoft_response")


def test_inactive_account_is_refused(client, account, monkeypatch, key):
    execute("UPDATE users SET is_active = FALSE WHERE id = %s", (account,))
    params = begin(client)
    stub_microsoft(monkeypatch, key, params, account)
    assert refused(client, finish(client, params), "account_not_authorized")


@pytest.mark.parametrize("own", [True, False])
def test_a_linked_identity_never_moves(client, account, monkeypatch, key, own):
    # Either this account has another Microsoft identity, or this identity belongs to another account.
    owner, subject = (account, "original") if own else (insert_target(), "permanent-object-id")
    execute("INSERT INTO microsoft_identities (user_id, subject, tenant_id) VALUES (%s, %s, %s)", (owner, subject, TENANT))
    params = begin(client)
    stub_microsoft(monkeypatch, key, params, account)
    assert refused(client, finish(client, params), "account_not_authorized")


def test_state_works_once_and_only_in_the_same_browser(client, account, monkeypatch, key):
    params = begin(client)
    post = stub_microsoft(monkeypatch, key, params, account)
    stranger = Client()
    assert refused(stranger, finish(stranger, params), "invalid_login_state")
    assert finish(client, params)["Location"] == "/"
    assert finish(client, params)["Location"] == "/login?error=invalid_login_state"
    assert post.call_count == 1


def test_a_google_attempt_cannot_be_finished_at_microsoft(client, account, monkeypatch, key):
    params = begin(client, "google")
    post = stub_microsoft(monkeypatch, key, params, account)
    assert refused(client, finish(client, params), "invalid_login_state")
    begin(client)  # Also not while a Microsoft attempt is waiting in the same browser.
    assert refused(client, finish(client, params), "invalid_login_state")
    post.assert_not_called()


def test_cancelling_uses_up_the_attempt(client, account, monkeypatch, key):
    params = begin(client)
    post = stub_microsoft(monkeypatch, key, params, account)
    assert refused(client, finish(client, params, error="access_denied"), "microsoft_login_cancelled")
    post.assert_not_called()
    assert fetch_one("SELECT COUNT(*) AS n FROM google_login_attempts")["n"] == 0


@pytest.mark.parametrize("failure,error", [
    ("timeout", "microsoft_unavailable"), ("keys", "microsoft_unavailable"),
    ("missing_token", "invalid_microsoft_response"), ("malformed_payload", "invalid_microsoft_response"),
])
def test_provider_failures_do_not_create_sessions(client, account, monkeypatch, key, failure, error):
    params = begin(client)
    post = stub_microsoft(monkeypatch, key, params, account)
    if failure == "timeout":
        post.side_effect = requests.Timeout("secret provider details")
    elif failure == "keys":
        microsoft.signing_keys.return_value.get_signing_key_from_jwt = Mock(side_effect=jwt.PyJWKClientConnectionError("x"))
    else:
        post.return_value.json.return_value = {} if failure == "missing_token" else []
    assert refused(client, finish(client, params), error)


def test_the_keys_come_from_the_company_tenant(monkeypatch, key):
    microsoft.signing_keys.cache_clear()
    keys = microsoft.signing_keys(TENANT)
    assert keys.uri == f"https://login.microsoftonline.com/{TENANT}/discovery/v2.0/keys"
    public = {**jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True), "kid": "test", "use": "sig"}
    monkeypatch.setattr(keys, "fetch_data", lambda: {"keys": [public]})
    token = jwt.encode({"sub": "x"}, key, algorithm="RS256", headers={"kid": "test"})
    assert jwt.decode(token, keys.get_signing_key_from_jwt(token).key, algorithms=["RS256"]) == {"sub": "x"}
    microsoft.signing_keys.cache_clear()


@pytest.mark.parametrize("name,value", [
    ("MICROSOFT_CLIENT_ID", ""), ("MICROSOFT_CLIENT_SECRET", ""), ("MICROSOFT_TENANT_ID", ""),
    ("MICROSOFT_TENANT_ID", "common"), ("MICROSOFT_TENANT_ID", "organizations"),
    ("MICROSOFT_REDIRECT_URI", "http://evil.test/accounts/microsoft/callback/"),
    ("MICROSOFT_REDIRECT_URI", "https://example.test/accounts/google/callback/"),
])
def test_stays_off_until_it_is_set_up_and_google_keeps_working(client, settings, name, value):
    setattr(settings, name, value)
    for page in ("login", "callback"):
        response = client.get(f"/accounts/microsoft/{page}/")
        assert refused(client, response, "microsoft_login_not_configured")
    assert begin(client, "google")["client_id"] == "test-google"


def test_sessions_end_when_microsoft_is_turned_off_or_the_link_is_removed(client, settings, account, monkeypatch, key):
    for turn_off in (lambda: setattr(settings, "MICROSOFT_TENANT_ID", ""),
                     lambda: setattr(settings, "MICROSOFT_TENANT_ID", OTHER_TENANT),
                     lambda: execute("DELETE FROM microsoft_identities")):
        settings.MICROSOFT_TENANT_ID = TENANT
        params = begin(client)
        stub_microsoft(monkeypatch, key, params, account)
        finish(client, params)
        assert client.get("/api/v1/me/").status_code == 200
        turn_off()
        assert client.get("/api/v1/me/").status_code == 401


@pytest.mark.parametrize("values,starts", [
    ({}, True), ({"MICROSOFT_CLIENT_ID": "only-this"}, False),
    ({"MICROSOFT_CLIENT_ID": "id", "MICROSOFT_CLIENT_SECRET": "secret", "MICROSOFT_TENANT_ID": TENANT}, True),
])
def test_production_starts_without_microsoft_but_not_with_half_of_it(values, starts):
    from apps.common.security.tests.test_crypto import PRODUCTION
    env = {**os.environ, **PRODUCTION, "MICROSOFT_TENANT_ID": "", "MICROSOFT_CLIENT_ID": "", "MICROSOFT_CLIENT_SECRET": "",
           "MICROSOFT_REDIRECT_URI": "https://intranet.example.test/accounts/microsoft/callback/", **values}
    result = subprocess.run([sys.executable, "-c", "import config.settings.production"], env=env, capture_output=True, text=True)
    assert (result.returncode == 0) is starts, result.stderr
    assert starts or "MICROSOFT_" in result.stderr

import base64
import hashlib
from io import StringIO
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client

from apps.accounts import google
from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.tests.test_account_services import insert_target

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def google_settings(settings):
    settings.DEBUG = True
    settings.GOOGLE_CLIENT_ID = "test-client.apps.googleusercontent.com"
    settings.GOOGLE_CLIENT_SECRET = "test-only-secret"
    settings.GOOGLE_ALLOWED_DOMAINS = ("example.test",)
    settings.GOOGLE_REDIRECT_URI = "http://localhost:3000/accounts/google/callback/"


@pytest.fixture
def account():
    return insert_target()


def begin(client):
    response = client.get("/accounts/google/login/")
    assert response.status_code == 302
    return {key: values[0] for key, values in parse_qs(urlsplit(response["Location"]).query).items()}


def stub_google(monkeypatch, params, account):
    claims = {
        "iss": "https://accounts.google.com", "aud": "test-client.apps.googleusercontent.com",
        "sub": "permanent-google-subject", "email": f"{account}@example.test",
        "email_verified": True, "hd": "example.test", "nonce": params["nonce"],
    }
    response = Mock()
    response.json.return_value = {"id_token": "signed-token", "access_token": "never-store-this"}
    post = Mock(return_value=response)
    verify = Mock(return_value=claims)
    monkeypatch.setattr(google.requests, "post", post)
    monkeypatch.setattr(google.id_token, "verify_oauth2_token", verify)
    return claims, post, verify


def finish(client, params, **extra):
    return client.get("/accounts/google/callback/", {"state": params["state"], "code": "code", **extra})


def test_successful_login_binds_subject_rotates_session_and_keeps_tokens_server_side(client, account, monkeypatch):
    params = begin(client)
    old_key = client.session.session_key
    claims, post, verify = stub_google(monkeypatch, params, account)
    response = finish(client, params, next="https://evil.test")
    assert response.status_code == 302
    assert response["Location"] == "/"
    assert "no-store" in response["Cache-Control"]
    assert response["Referrer-Policy"] == "no-referrer"
    assert client.session.session_key != old_key
    assert client.session["user_id"] == str(account)
    assert 0 < client.session.get_expiry_age() <= 8 * 60 * 60
    assert "access_token" not in client.session and "id_token" not in client.session
    assert fetch_one("SELECT subject FROM google_identities WHERE user_id = %s", (account,))["subject"] == claims["sub"]
    assert client.get("/api/v1/me/").status_code == 200
    assert verify.call_args.kwargs["audience"] == "test-client.apps.googleusercontent.com"
    data = post.call_args.kwargs["data"]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(data["code_verifier"].encode()).digest()).rstrip(b"=").decode()
    assert params["code_challenge"] == challenge
    assert params["code_challenge_method"] == "S256"
    assert params["scope"] == "openid email"
    assert post.call_args.kwargs["timeout"] == 10
    assert fetch_one("SELECT COUNT(*) AS n FROM google_login_attempts")["n"] == 0
    assert {row["action"] for row in fetch_all("SELECT action FROM audit_events")} == {"google_identity.linked", "session.login"}


@pytest.mark.parametrize("updates", [
    {"hd": "gmail.com"}, {"hd": None}, {"email": "outsider@gmail.com"},
    {"email": "outsider@sub.example.test"}, {"email_verified": False},
    {"email_verified": "true"}, {"nonce": "wrong"}, {"sub": ""},
    {"iss": "https://evil.test"}, {"aud": "another-client"}, {"azp": "another-client"},
])
def test_disallowed_google_identity_is_rejected(client, account, monkeypatch, updates):
    params = begin(client)
    claims, _, _ = stub_google(monkeypatch, params, account)
    claims.update(updates)
    assert finish(client, params).status_code == 403
    assert "user_id" not in client.session
    assert fetch_one("SELECT COUNT(*) AS n FROM google_identities")["n"] == 0


def test_unlisted_user_is_not_automatically_registered(client, account, monkeypatch):
    params = begin(client)
    claims, _, _ = stub_google(monkeypatch, params, account)
    claims["email"] = "not-added@example.test"
    assert finish(client, params).status_code == 403
    assert fetch_one("SELECT COUNT(*) AS n FROM users")["n"] == 1


def test_inactive_account_cannot_log_in(client, account, monkeypatch):
    params = begin(client)
    stub_google(monkeypatch, params, account)
    execute("UPDATE users SET is_active = FALSE WHERE id = %s", (account,))
    assert finish(client, params).status_code == 403


def test_existing_subject_cannot_be_replaced_on_email_match(client, account, monkeypatch):
    execute("INSERT INTO google_identities (user_id, subject, hosted_domain) VALUES (%s, 'original', 'example.test')", (account,))
    params = begin(client)
    stub_google(monkeypatch, params, account)
    assert finish(client, params).status_code == 403


def test_google_subject_cannot_be_reassigned_to_another_account(client, account, monkeypatch):
    other = insert_target()
    execute("INSERT INTO google_identities (user_id, subject, hosted_domain) VALUES (%s, 'permanent-google-subject', 'example.test')", (other,))
    params = begin(client)
    stub_google(monkeypatch, params, account)
    assert finish(client, params).status_code == 403


def test_callback_cannot_be_replayed(client, account, monkeypatch):
    params = begin(client)
    _, post, _ = stub_google(monkeypatch, params, account)
    assert finish(client, params).status_code == 302
    assert finish(client, params).status_code == 400
    assert post.call_count == 1


def test_state_is_bound_to_initiating_browser(client, account, monkeypatch):
    params = begin(client)
    _, post, _ = stub_google(monkeypatch, params, account)
    assert finish(Client(), params).status_code == 400
    post.assert_not_called()
    assert finish(client, params).status_code == 302


@pytest.mark.parametrize("mode", ["expired", "wrong", "missing", "unicode"])
def test_invalid_state_never_exchanges_code(client, account, monkeypatch, mode):
    params = begin(client)
    _, post, _ = stub_google(monkeypatch, params, account)
    if mode == "expired":
        execute("UPDATE google_login_attempts SET expires_at = now() - interval '1 minute'")
    else:
        params["state"] = {"wrong": "wrong", "missing": "", "unicode": "\u2603"}[mode]
    assert finish(client, params).status_code == 400
    post.assert_not_called()


def test_google_cancellation_consumes_attempt(client, account, monkeypatch):
    params = begin(client)
    _, post, _ = stub_google(monkeypatch, params, account)
    assert finish(client, params, error="access_denied").status_code == 400
    post.assert_not_called()
    assert fetch_one("SELECT COUNT(*) AS n FROM google_login_attempts")["n"] == 0


@pytest.mark.parametrize("failure", ["timeout", "bad_token", "missing_token", "malformed_payload"])
def test_google_failures_do_not_create_sessions(client, account, monkeypatch, failure):
    params = begin(client)
    _, post, verify = stub_google(monkeypatch, params, account)
    if failure == "timeout":
        post.side_effect = requests.Timeout("secret provider details")
    elif failure == "bad_token":
        verify.side_effect = ValueError("secret token details")
    elif failure == "missing_token":
        post.return_value.json.return_value = {}
    else:
        post.return_value.json.return_value = []
    response = finish(client, params)
    assert response.status_code == (502 if failure == "timeout" else 403)
    assert b"secret" not in response.content
    assert "user_id" not in client.session


def test_repeated_google_login_uses_existing_binding(client, account, monkeypatch):
    for _ in range(2):
        params = begin(client)
        stub_google(monkeypatch, params, account)
        assert finish(client, params).status_code == 302
    assert fetch_one("SELECT COUNT(*) AS n FROM google_identities")["n"] == 1


@pytest.mark.parametrize("field,value", [
    ("GOOGLE_CLIENT_ID", ""), ("GOOGLE_CLIENT_SECRET", ""), ("GOOGLE_ALLOWED_DOMAINS", ()),
    ("GOOGLE_ALLOWED_DOMAINS", ("gmail.com",)), ("GOOGLE_ALLOWED_DOMAINS", ("*.example.test",)),
    ("GOOGLE_REDIRECT_URI", "http://evil.test/accounts/google/callback/"),
    ("GOOGLE_REDIRECT_URI", "https://example.test/other/"),
])
def test_login_fails_closed_when_unconfigured(client, settings, field, value):
    setattr(settings, field, value)
    assert client.get("/accounts/google/login/").status_code == 503
    assert client.get("/accounts/google/callback/").status_code == 503


def test_logout_requires_post_and_csrf_and_revokes_session(account, monkeypatch):
    client = Client(enforce_csrf_checks=True)
    params = begin(client)
    stub_google(monkeypatch, params, account)
    assert finish(client, params).status_code == 302
    old_cookie = client.cookies["sessionid"].value
    assert client.get("/accounts/logout/").status_code == 405
    assert client.post("/accounts/logout/").status_code == 403
    csrf = client.get("/accounts/csrf/").json()["csrfToken"]
    assert client.post("/accounts/logout/", HTTP_X_CSRFTOKEN=csrf).status_code == 200
    assert client.get("/api/v1/me/").status_code == 401
    replay_client = Client()
    replay_client.cookies["sessionid"] = old_cookie
    assert replay_client.get("/api/v1/me/").status_code == 401
    assert fetch_one("SELECT action FROM audit_events WHERE action = 'session.logout'")


def test_bootstrap_creates_first_super_admin_with_default_permissions():
    call_command("bootstrap_super_admin", email="boss@example.test", name="Boss", stdout=StringIO())
    user = fetch_one("SELECT id, role FROM users WHERE email = 'boss@example.test'")
    assert user["role"] == "super_admin"
    keys = {p["key"] for p in fetch_all("SELECT p.key FROM permissions p JOIN user_permissions up ON up.permission_id = p.id WHERE up.user_id = %s", (user["id"],))}
    assert "departments.manage" in keys and "calls.log" not in keys
    with pytest.raises(CommandError, match="already exists"):
        call_command("bootstrap_super_admin", email="second@example.test", name="Second")


@pytest.mark.parametrize("email", ["personal@gmail.com", "bad", "person@other.test"])
def test_bootstrap_refuses_noncompany_email(email):
    with pytest.raises(CommandError):
        call_command("bootstrap_super_admin", email=email, name="Person")


def test_production_rejects_http_callback_and_accepts_https(client, settings):
    settings.DEBUG = False
    assert client.get("/accounts/google/login/").status_code == 503
    settings.GOOGLE_REDIRECT_URI = "https://intranet.example.test/accounts/google/callback/"
    assert client.get("/accounts/google/login/").status_code == 302


def test_bootstrap_refuses_existing_email_without_elevating_it(account):
    with pytest.raises(CommandError, match="already exists"):
        call_command("bootstrap_super_admin", email=f"{account}@example.test", name="Already exists")
    assert fetch_one("SELECT role FROM users WHERE id = %s", (account,))["role"] == "employee"

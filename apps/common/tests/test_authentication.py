from apps.common import permissions as P
from uuid import uuid4

import pytest


@pytest.fixture(autouse=True)
def company_domain(settings):
    settings.GOOGLE_ALLOWED_DOMAINS = ("example.test",)


def create_user(*, is_active=True, role="employee", permissions=()):
    from django.db import connection

    user_id = uuid4()
    with connection.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO users (id, email, name, role, is_active)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (user_id, f"{user_id}@example.test", "Test User", role, is_active),
        )
        for permission_key in P.expand(permissions):
            cursor.execute(
                """
                INSERT INTO user_permissions (user_id, permission_id, granted_by)
                SELECT %s, p.id, %s
                FROM permissions AS p
                WHERE p.key = %s
                """,
                (user_id, user_id, permission_key),
            )
        cursor.execute(
            "INSERT INTO google_identities (user_id, subject, hosted_domain) VALUES (%s, %s, %s)",
            (user_id, str(user_id), "example.test"),
        )
    return user_id


def login_session(client, user_id):
    session = client.session
    session["user_id"] = str(user_id)
    session["google_subject"] = str(user_id)
    session["authenticated_email"] = f"{user_id}@example.test"
    session.save()


@pytest.mark.django_db
def test_me_requires_identity(client):
    response = client.get("/api/v1/me/")

    assert response.status_code == 401


@pytest.mark.django_db
def test_me_rejects_malformed_user_id(client):
    response = client.get("/api/v1/me/", HTTP_X_DEV_USER_ID="not-a-uuid")

    assert response.status_code == 401


@pytest.mark.django_db
def test_me_returns_active_user_and_explicit_permissions(client):
    user_id = create_user(permissions=("reviews.do",))
    login_session(client, user_id)
    response = client.get("/api/v1/me/")

    assert response.status_code == 200
    assert response.json() == {
        "id": str(user_id),
        "email": f"{user_id}@example.test",
        "name": "Test User",
        "role": "employee",
        "permissions": sorted(P.expand(["reviews.do"])),
        "is_joining": False,
        "company_domain": "example.test",
    }


@pytest.mark.django_db
def test_me_rejects_inactive_user(client):
    user_id = create_user(is_active=False)
    login_session(client, user_id)
    response = client.get("/api/v1/me/")

    assert response.status_code == 401


@pytest.mark.django_db
def test_development_header_never_authenticates(client):
    user_id = create_user()

    response = client.get("/api/v1/me/", HTTP_X_DEV_USER_ID=str(user_id))

    assert response.status_code == 401


@pytest.mark.django_db
def test_permission_revocation_takes_effect_on_next_request(client):
    from apps.common.db.queries import execute

    user_id = create_user(permissions=("reviews.do",))
    login_session(client, user_id)
    assert client.get("/api/v1/me/").json()["permissions"] == sorted(P.expand(["reviews.do"]))
    execute("DELETE FROM user_permissions WHERE user_id = %s", (user_id,))
    assert client.get("/api/v1/me/").json()["permissions"] == []


@pytest.mark.django_db
def test_deactivated_session_loses_access_on_next_request(client):
    from apps.common.db.queries import execute

    user_id = create_user()
    login_session(client, user_id)
    assert client.get("/api/v1/me/").status_code == 200
    execute("UPDATE users SET is_active = FALSE WHERE id = %s", (user_id,))
    assert client.get("/api/v1/me/").status_code == 401
    assert "user_id" not in client.session


@pytest.mark.django_db
def test_removed_company_domain_invalidates_session(client, settings):
    user_id = create_user()
    login_session(client, user_id)
    settings.GOOGLE_ALLOWED_DOMAINS = ("other.test",)
    assert client.get("/api/v1/me/").status_code == 401


@pytest.mark.django_db
def test_changed_email_invalidates_existing_session(client):
    from apps.common.db.queries import execute

    user_id = create_user()
    login_session(client, user_id)
    execute("UPDATE users SET email = 'changed@example.test' WHERE id = %s", (user_id,))
    assert client.get("/api/v1/me/").status_code == 401


@pytest.mark.django_db
def test_expired_session_cannot_authenticate(client):
    user_id = create_user()
    login_session(client, user_id)
    session = client.session
    session.set_expiry(-1)
    session.save()
    assert client.get("/api/v1/me/").status_code == 401

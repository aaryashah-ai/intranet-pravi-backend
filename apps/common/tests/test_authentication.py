from uuid import uuid4

import pytest
from django.test import override_settings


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
        for permission_key in permissions:
            cursor.execute(
                """
                INSERT INTO user_permissions (user_id, permission_id, granted_by)
                SELECT %s, p.id, %s
                FROM permissions AS p
                WHERE p.key = %s
                """,
                (user_id, user_id, permission_key),
            )
    return user_id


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

    response = client.get("/api/v1/me/", HTTP_X_DEV_USER_ID=str(user_id))

    assert response.status_code == 200
    assert response.json() == {
        "id": str(user_id),
        "email": f"{user_id}@example.test",
        "name": "Test User",
        "role": "employee",
        "permissions": ["reviews.do"],
    }


@pytest.mark.django_db
def test_me_rejects_inactive_user(client):
    user_id = create_user(is_active=False)

    response = client.get("/api/v1/me/", HTTP_X_DEV_USER_ID=str(user_id))

    assert response.status_code == 401


@pytest.mark.django_db
@override_settings(DEV_AUTH_ENABLED=False)
def test_development_identity_is_disabled_when_setting_is_off(client):
    user_id = create_user()

    response = client.get("/api/v1/me/", HTTP_X_DEV_USER_ID=str(user_id))

    assert response.status_code == 401


@pytest.mark.django_db
def test_permission_revocation_takes_effect_on_next_request(client):
    from apps.common.db.queries import execute

    user_id = create_user(permissions=("reviews.do",))
    headers = {"HTTP_X_DEV_USER_ID": str(user_id)}
    assert client.get("/api/v1/me/", **headers).json()["permissions"] == ["reviews.do"]
    execute("DELETE FROM user_permissions WHERE user_id = %s", (user_id,))
    assert client.get("/api/v1/me/", **headers).json()["permissions"] == []

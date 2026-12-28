import pytest


def test_root_returns_service_metadata(client):
    response = client.get("/")

    assert response.status_code == 200
    assert response.json() == {
        "service": "pravi-intranet-api",
        "api": "/api/v1/",
    }


def test_health_endpoint_returns_ok_and_request_id(client):
    response = client.get("/api/v1/health/")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "pravi-intranet-api",
    }
    request_id = response["X-Request-ID"]
    assert len(request_id) == 32
    assert all(character in "0123456789abcdef" for character in request_id)


@pytest.mark.django_db
def test_initial_business_schema_is_applied(db):
    from django.db import connection

    tables = set(connection.introspection.table_names())

    assert {"users", "permissions", "user_permissions", "jobs", "applications", "settings"} <= tables

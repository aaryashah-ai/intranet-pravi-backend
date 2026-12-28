from django.test import Client, override_settings
from django.urls import include, path
from ninja import NinjaAPI

from apps.common.authentication import GoogleSessionAuth
from apps.common.tests.test_authentication import create_user, login_session

import pytest

test_api = NinjaAPI(auth=GoogleSessionAuth(), urls_namespace="csrf-test-api")


@test_api.post("/write/")
def write(request):
    return {"ok": True}


urlpatterns = [path("test-api/", test_api.urls), path("", include("config.urls"))]


@pytest.mark.django_db
@override_settings(ROOT_URLCONF=__name__, GOOGLE_ALLOWED_DOMAINS=("example.test",))
def test_ninja_mutations_require_csrf_even_with_valid_session():
    client = Client(enforce_csrf_checks=True)
    user_id = create_user()
    login_session(client, user_id)
    assert client.post("/test-api/write/").status_code == 403
    csrf = client.get("/accounts/csrf/").json()["csrfToken"]
    assert client.post("/test-api/write/", HTTP_X_CSRFTOKEN=csrf).status_code == 200
    assert client.post("/test-api/write/", HTTP_X_CSRFTOKEN=csrf, HTTP_ORIGIN="https://evil.test").status_code == 403

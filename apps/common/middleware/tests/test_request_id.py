from django.http import JsonResponse
from django.test import RequestFactory

from apps.common.middleware.request_id import RequestIdMiddleware


def test_request_id_is_generated_and_returned():
    request = RequestFactory().get("/", HTTP_X_REQUEST_ID="client-provided-id")
    middleware = RequestIdMiddleware(lambda request: JsonResponse({"ok": True}))

    response = middleware(request)

    assert response.status_code == 200
    assert response["X-Request-ID"] == request.request_id
    assert response["X-Request-ID"] != "client-provided-id"
    assert len(response["X-Request-ID"]) == 32


def test_request_ids_are_unique_per_request():
    middleware = RequestIdMiddleware(lambda request: JsonResponse({"ok": True}))
    first = middleware(RequestFactory().get("/"))["X-Request-ID"]
    second = middleware(RequestFactory().get("/"))["X-Request-ID"]

    assert first != second

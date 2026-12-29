from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import include, path

from apps.core.api.urls import api


def root(request):
    if settings.STAGING_LOGIN_CODE:
        return redirect("staging-login")
    return JsonResponse({"service": "pravi-intranet-api", "api": "/api/v1/"})


urlpatterns = [
    path("accounts/", include("apps.accounts.urls")),
    path("", root, name="root"),
    path("api/v1/", api.urls),
]

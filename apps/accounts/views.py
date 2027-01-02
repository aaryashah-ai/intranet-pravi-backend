"""Same-origin browser endpoints; Django middleware protects POST logout with CSRF."""

from urllib.parse import urlencode

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.http import Http404, HttpResponseRedirect, JsonResponse
from django.middleware.csrf import get_token, rotate_token
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_variables
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts import microsoft, queries
from apps.accounts.configuration import validate_google_configuration, validate_microsoft_configuration
from apps.accounts.google import LoginError, exchange_and_verify
from apps.accounts.services import (
    consume_login, digest, resolve_account, resolve_microsoft_account, resolve_staging_account, start_login,
    start_microsoft_login,
)
from apps.common.authentication import authenticate_session, signed_in_with_staging_code
from apps.common.services.audit import record_event


def configuration_error():
    try:
        validate_google_configuration()
    except (ImproperlyConfigured, ValueError):
        return JsonResponse({"error": "google_login_not_configured"}, status=503)
    return None


def start_session(request, user_id, email, **proof):
    # Flush anonymous/old sessions instead of carrying an existing identity into a new login.
    request.session.flush()
    request.session["user_id"] = str(user_id)
    request.session["authenticated_email"] = email.strip().lower()
    request.session.update(proof)
    request.session.set_expiry(settings.SESSION_COOKIE_AGE)
    rotate_token(request)


@never_cache
@require_GET
def csrf_token(request):
    return JsonResponse({"csrfToken": get_token(request)})


@never_cache
@require_GET
def google_login(request):
    error = configuration_error()
    if error is not None:
        return error
    return HttpResponseRedirect(start_login(request))


@never_cache
@require_GET
@sensitive_variables()
def google_callback(request):
    error = configuration_error()
    if error is not None:
        return error
    try:
        attempt = consume_login(request)
        code = request.GET.get("code", "")
        if request.GET.get("error") or not code or len(code) > 4096:
            raise LoginError("google_login_cancelled", 400)
        claims = exchange_and_verify(code=code, verifier=attempt["code_verifier"], nonce=attempt["nonce"])
        user_id = resolve_account(claims)
    except LoginError as exc:
        response = JsonResponse({"error": exc.code}, status=exc.status)
    else:
        start_session(request, user_id, claims["email"], google_subject=claims["sub"])
        response = HttpResponseRedirect("/")
    response["Referrer-Policy"] = "no-referrer"
    return response


def login_page(error):
    """Back to the sign-in page, which shows the text for this error."""
    response = HttpResponseRedirect("/login?" + urlencode({"error": error}))
    response["Referrer-Policy"] = "no-referrer"
    return response


def microsoft_is_configured():
    try:
        validate_microsoft_configuration()
    except (ImproperlyConfigured, ValueError):
        return False
    return True


@never_cache
@require_GET
def microsoft_login(request):
    if not microsoft_is_configured():
        return login_page("microsoft_login_not_configured")
    return HttpResponseRedirect(start_microsoft_login(request))


@never_cache
@require_GET
@sensitive_variables()
def microsoft_callback(request):
    if not microsoft_is_configured():
        return login_page("microsoft_login_not_configured")
    try:
        attempt = consume_login(request, "microsoft")
        code = request.GET.get("code", "")
        if request.GET.get("error") or not code or len(code) > 4096:
            raise LoginError("microsoft_login_cancelled", 400)
        claims = microsoft.exchange_and_verify(code=code, verifier=attempt["code_verifier"], nonce=attempt["nonce"])
        user_id = resolve_microsoft_account(claims)
    except LoginError as exc:
        return login_page(exc.code)
    start_session(request, user_id, claims["preferred_username"], microsoft_subject=claims["oid"])
    response = HttpResponseRedirect("/")
    response["Referrer-Policy"] = "no-referrer"
    return response


@never_cache
@require_http_methods(["GET", "POST"])
@sensitive_variables()
def staging_login(request):
    if not settings.STAGING_LOGIN_CODE:
        raise Http404
    page = {"accounts": queries.demo_accounts(), "user": authenticate_session(request)}
    # Someone who already gave the code can switch to another person without typing it again.
    page["code_known"] = page["user"] is not None and signed_in_with_staging_code(request.session)
    if request.method == "GET":
        return render(request, "accounts/staging_login.html", page)
    email = request.POST.get("email", "")
    code = settings.STAGING_LOGIN_CODE if page["code_known"] else request.POST.get("code", "")
    try:
        user_id = resolve_staging_account(email=email, code=code)
    except LoginError as exc:
        return render(request, "accounts/staging_login.html", {**page, "failed": True}, status=exc.status)
    # Changing the code also ends every session that was started with it.
    start_session(request, user_id, email, staging_code_hash=digest(settings.STAGING_LOGIN_CODE))
    return HttpResponseRedirect("/")


@never_cache
@require_POST
def logout(request):
    user = authenticate_session(request)
    if user is not None:
        record_event(actor_id=user.id, action="session.logout", entity="users", entity_id=user.id,
                     old_value={"authenticated": True}, new_value={"authenticated": False})
    request.session.flush()
    rotate_token(request)
    return JsonResponse({"detail": "Logged out"})

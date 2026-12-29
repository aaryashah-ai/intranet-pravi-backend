import requests


class ProviderError(Exception):
    """Carries a fixed code only: provider responses can contain attendee details or tokens."""

    def __init__(self, code, *, retryable=True):
        super().__init__(code)
        self.code = code
        self.retryable = retryable


def call(provider, method, url, *, allow=(), **kwargs):
    try:
        response = requests.request(method, url, timeout=15, **kwargs)
    except requests.RequestException as exc:
        raise ProviderError(f'{provider}_unavailable') from exc
    status = response.status_code
    if status >= 400 and status not in allow:
        # 401/403 include expired access and quota limits, which can recover without a new booking.
        raise ProviderError(f'{provider}_http_{status}', retryable=status in (401, 403, 408, 429) or status >= 500)
    return response


def body(provider, response):
    try:
        data = response.json()
    except ValueError as exc:
        raise ProviderError(f'{provider}_invalid_response') from exc
    if not isinstance(data, dict):
        raise ProviderError(f'{provider}_invalid_response')
    return data


def access_token(provider, url, **kwargs):
    response = call(provider, 'POST', url, allow=(400, 401), **kwargs)
    if response.status_code in (400, 401):
        # A revoked or wrong company credential affects every interview, so allow time to repair it.
        raise ProviderError(f'{provider}_auth_failed')
    token = body(provider, response).get('access_token')
    if not isinstance(token, str) or not token:
        raise ProviderError(f'{provider}_invalid_response')
    return token

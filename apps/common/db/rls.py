"""Tell PostgreSQL which user a request acts for, so row-level security policies can apply."""
from contextlib import contextmanager
from functools import wraps

from django.db import transaction

from .queries import fetch_one


@contextmanager
def rls_context(user_id):
    # The setting ends with the transaction, so a reused connection never keeps the previous user.
    with transaction.atomic():
        fetch_one("SELECT set_config('app.current_user_id', %s, true) AS value", (str(user_id),))
        yield


def with_rls(view):
    """Run an authenticated API operation inside the signed-in user's row-level security context."""
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        with rls_context(request.auth.id):
            return view(request, *args, **kwargs)
    return wrapped

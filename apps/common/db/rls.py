"""Tell PostgreSQL which user a request acts for, so row-level security policies can apply."""
from contextlib import contextmanager
from functools import wraps

from django.db import transaction

from .queries import fetch_one


@contextmanager
def rls_context(user_id):
    # The setting ends with the transaction, so a reused connection never keeps the previous user.
    with transaction.atomic():
        before = fetch_one("SELECT current_setting('app.current_user_id', true) AS value")["value"]
        _act_for(user_id)
        yield
        # Inside another context, the rest of that one goes on for its own user. After an error the rollback does this.
        _act_for(before or "")


def _act_for(user_id):
    fetch_one("SELECT set_config('app.current_user_id', %s, true) AS value", (str(user_id),))


def with_rls(view):
    """Run an authenticated API operation inside the signed-in user's row-level security context."""
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        with rls_context(request.auth.id):
            return view(request, *args, **kwargs)
    return wrapped

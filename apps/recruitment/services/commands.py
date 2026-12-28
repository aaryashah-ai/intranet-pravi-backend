import hashlib
import hmac
import json
from django.conf import settings
from ninja.errors import HttpError
from apps.recruitment.queries import workflow


def once(actor, operation, request_id, payload, run, application_id=None):
    """Caller holds the shared write lock; persist structural results in its transaction."""
    digest = hmac.new(settings.SECRET_KEY.encode(), json.dumps(payload, sort_keys=True, default=str).encode(), hashlib.sha256).hexdigest()
    old = workflow.command(actor.id, operation, request_id)
    if old:
        if old['payload_hash'] != digest:
            raise HttpError(409, 'Request ID was already used with different data')
        return old['result']
    result = run()
    workflow.save_command(actor.id, operation, request_id, digest, result, application_id)
    return result

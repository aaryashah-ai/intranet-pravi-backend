"""The Approve and Reject buttons in leave emails.

Both open the intranet, where the approver has to be signed in. Approve also carries a signed key for this approver and
this request, so that nobody can make an approver approve something by sending them a link of their own. Opening the
link changes nothing by itself, because mail programs open links to check them: the page sends the key.
"""
from __future__ import annotations

from urllib.parse import urlencode
from uuid import UUID

from django.core import signing
from ninja.errors import HttpError

from apps.common.authentication import AuthenticatedUser
from apps.hrms.services.approvals import approve_leave_request
from apps.hrms.services.withdrawals import approve_withdrawal

SALT = "leave-email-answer"
MAX_AGE_SECONDS = 30 * 24 * 60 * 60


def answer_links(data: dict) -> list[tuple[str, str]]:
    """Label and path of each button for a queued message. Made while sending, so the key is not stored."""
    if "answer_by" not in data:
        return []
    key = signing.dumps([data["answer_by"], data["request_id"], data.get("withdrawal_id")], salt=SALT)
    path = f"/leave/approvals/{data['request_id']}"
    return [("Approve", f"{path}?{urlencode({'answer': 'accept', 'key': key})}"), ("Reject", f"{path}?answer=reject")]


def accept_from_email(actor: AuthenticatedUser, *, request_id: UUID, key: str) -> dict:
    try:
        user_id, signed_request, withdrawal_id = signing.loads(key, salt=SALT, max_age=MAX_AGE_SECONDS)
    except signing.SignatureExpired as exc:
        raise HttpError(400, "This email is more than 30 days old. Answer the request here instead") from exc
    except (signing.BadSignature, ValueError, TypeError) as exc:
        raise HttpError(400, "This link is not complete. Answer the request here instead") from exc
    if signed_request != str(request_id):
        raise HttpError(400, "This link belongs to another request")
    if user_id != str(actor.id):
        raise HttpError(403, "This email was sent to someone else. Sign in with the account that received it")
    if withdrawal_id is not None:
        return approve_withdrawal(actor, withdrawal_id=UUID(withdrawal_id))
    return approve_leave_request(actor, request_id=request_id)

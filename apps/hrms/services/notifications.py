"""Transactional leave notification & outbox service (portal + email + Slack).

Never performs external network calls inside database transactions and never
includes private leave reasons or decision notes in alerts.
"""

from __future__ import annotations

from uuid import UUID

from ninja.errors import HttpError

from apps.common.authentication import AuthenticatedUser
from apps.hrms.queries import notifications as notification_queries


def _date_span_label(ctx: dict) -> str:
    from_iso = ctx["from_day"].isoformat()
    to_iso = ctx["to_day"].isoformat()
    return from_iso if from_iso == to_iso else f"{from_iso} to {to_iso}"


def _enqueue_portal_and_channels(
    *,
    request_id: UUID,
    event: str,
    created_by: UUID | None,
    recipient_user_id: UUID,
    recipient_email: str,
    cc_emails: list[str],
    title: str,
    link: str,
    subject: str,
    body: str,
    metadata: dict,
) -> None:
    notification_queries.insert_notification(
        user_id=recipient_user_id,
        kind=f"leave.{event}",
        title=title,
        link=link,
    )
    for channel in ("email", "slack"):
        notification_queries.insert_outbox_if_absent(
            dedupe_key=f"leave:{request_id}:{event}:{channel}:{recipient_user_id}",
            created_by=created_by,
            channel=channel,
            to_email=recipient_email,
            cc_emails=cc_emails if channel == "email" else [],
            subject=subject,
            body=body,
            data={**metadata, "link": link},
        )


def notify_leave_submitted(*, actor_user_id: UUID, request_id: UUID) -> None:
    """Notify assigned manager + applicant's chosen CC recipients (never auto-copy HR)."""
    ctx = notification_queries.get_request_notification_context(request_id)
    if ctx is None:
        return

    span = _date_span_label(ctx)
    days = str(ctx["days"])
    cc_list = ctx["cc_recipients"]
    cc_emails = [row["email"] for row in cc_list]
    metadata = {
        "request_id": str(request_id),
        "event": "submitted",
        "from_day": ctx["from_day"].isoformat(),
        "to_day": ctx["to_day"].isoformat(),
        "days": days,
    }

    _enqueue_portal_and_channels(
        request_id=request_id,
        event="submitted",
        created_by=actor_user_id,
        recipient_user_id=ctx["approver_user_id"],
        recipient_email=ctx["approver_email"],
        cc_emails=cc_emails,
        title=f"{ctx['applicant_name']} requested {days} day(s) leave ({span})",
        link=f"/leave/approvals/{request_id}",
        subject=f"Leave approval needed: {ctx['applicant_name']} ({span})",
        body=f"{ctx['applicant_name']} requested {days} working day(s) of leave for {span}.",
        metadata=metadata,
    )

    for cc in cc_list:
        if cc["user_id"] == ctx["approver_user_id"]:
            continue
        notification_queries.insert_notification(
            user_id=cc["user_id"],
            kind="leave.submitted_cc",
            title=f"CC: {ctx['applicant_name']} requested leave ({span})",
            link=f"/leave/requests/{request_id}",
        )
        notification_queries.insert_outbox_if_absent(
            dedupe_key=f"leave:{request_id}:submitted:slack:{cc['user_id']}",
            created_by=actor_user_id,
            channel="slack",
            to_email=cc["email"],
            cc_emails=[],
            subject=f"CC: Leave request from {ctx['applicant_name']}",
            body=f"{ctx['applicant_name']} requested {days} working day(s) of leave for {span}.",
            data={**metadata, "link": f"/leave/requests/{request_id}", "role": "cc"},
        )


def notify_leave_reassigned(*, actor_user_id: UUID, request_id: UUID) -> None:
    """Tell the new approver only. The applicant and copied colleagues have nothing to do."""
    ctx = notification_queries.get_request_notification_context(request_id)
    if ctx is None:
        return
    span = _date_span_label(ctx)
    _enqueue_portal_and_channels(
        request_id=request_id,
        event="reassigned",
        created_by=actor_user_id,
        recipient_user_id=ctx["approver_user_id"],
        recipient_email=ctx["approver_email"],
        cc_emails=[],
        title=f"{ctx['applicant_name']}'s leave request ({span}) now needs your approval",
        link=f"/leave/approvals/{request_id}",
        subject=f"Leave approval needed: {ctx['applicant_name']} ({span})",
        body=f"{ctx['applicant_name']}'s leave request for {span} now needs your approval.",
        metadata={"request_id": str(request_id), "event": "reassigned"},
    )


def notify_leave_decision(*, actor_user_id: UUID, request_id: UUID, decision: str) -> None:
    """Notify applicant + chosen CC recipients of approval, rejection, or cancellation."""
    ctx = notification_queries.get_request_notification_context(request_id)
    if ctx is None:
        return

    span = _date_span_label(ctx)
    days = str(ctx["days"])
    cc_list = ctx["cc_recipients"]
    cc_emails = [row["email"] for row in cc_list]
    metadata = {
        "request_id": str(request_id),
        "event": decision,
        "from_day": ctx["from_day"].isoformat(),
        "to_day": ctx["to_day"].isoformat(),
        "days": days,
    }

    _enqueue_portal_and_channels(
        request_id=request_id,
        event=decision,
        created_by=actor_user_id,
        recipient_user_id=ctx["applicant_user_id"],
        recipient_email=ctx["applicant_email"],
        cc_emails=cc_emails,
        title=f"Your leave request ({span}) was {decision}",
        link=f"/leave/requests/{request_id}",
        subject=f"Leave request {decision}: {span}",
        body=f"Leave request for {ctx['applicant_name']} ({days} working day(s), {span}) was {decision}.",
        metadata=metadata,
    )

    for cc in cc_list:
        if cc["user_id"] == ctx["applicant_user_id"]:
            continue
        notification_queries.insert_notification(
            user_id=cc["user_id"],
            kind=f"leave.{decision}_cc",
            title=f"CC: {ctx['applicant_name']}'s leave ({span}) was {decision}",
            link=f"/leave/requests/{request_id}",
        )
        notification_queries.insert_outbox_if_absent(
            dedupe_key=f"leave:{request_id}:{decision}:slack:{cc['user_id']}",
            created_by=actor_user_id,
            channel="slack",
            to_email=cc["email"],
            cc_emails=[],
            subject=f"CC: Leave request {decision}",
            body=f"{ctx['applicant_name']}'s leave request ({span}) was {decision}.",
            data={**metadata, "link": f"/leave/requests/{request_id}", "role": "cc"},
        )


def notify_leave_escalated(*, actor_user_id: UUID | None, request_id: UUID) -> None:
    """Notify leave.manage HR users, original manager, and applicant on escalation."""
    ctx = notification_queries.get_request_notification_context(request_id)
    if ctx is None:
        return

    span = _date_span_label(ctx)
    days = str(ctx["days"])
    metadata = {
        "request_id": str(request_id),
        "event": "escalated",
        "from_day": ctx["from_day"].isoformat(),
        "to_day": ctx["to_day"].isoformat(),
        "days": days,
    }

    seen_users: set[UUID] = set()
    for hr_user in notification_queries.list_leave_manage_recipients():
        uid = hr_user["id"]
        if uid == ctx["applicant_user_id"] or uid in seen_users:
            continue
        seen_users.add(uid)
        _enqueue_portal_and_channels(
            request_id=request_id,
            event="escalated",
            created_by=actor_user_id,
            recipient_user_id=uid,
            recipient_email=hr_user["email"],
            cc_emails=[],
            title=f"Escalated leave request: {ctx['applicant_name']} ({span})",
            link=f"/leave/approvals/{request_id}",
            subject=f"Escalated leave approval needed: {ctx['applicant_name']} ({span})",
            body=f"Leave request from {ctx['applicant_name']} ({days} day(s), {span}) has been escalated to HR.",
            metadata=metadata,
        )

    for uid, email, link in (
        (ctx["approver_user_id"], ctx["approver_email"], f"/leave/approvals/{request_id}"),
        (ctx["applicant_user_id"], ctx["applicant_email"], f"/leave/requests/{request_id}"),
    ):
        if uid in seen_users:
            continue
        seen_users.add(uid)
        _enqueue_portal_and_channels(
            request_id=request_id,
            event="escalated",
            created_by=actor_user_id,
            recipient_user_id=uid,
            recipient_email=email,
            cc_emails=[],
            title=f"Leave request ({span}) escalated to HR",
            link=link,
            subject=f"Leave request escalated to HR: {ctx['applicant_name']} ({span})",
            body=f"Leave request for {ctx['applicant_name']} ({span}) has been escalated to HR.",
            metadata=metadata,
        )


def list_my_notifications(
    actor: AuthenticatedUser,
    *,
    unread_only: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> list[dict]:
    if limit < 1 or limit > 200:
        raise HttpError(400, "limit must be between 1 and 200")
    if offset < 0:
        raise HttpError(400, "offset cannot be negative")
    return notification_queries.list_notifications_for_user(
        actor.id, unread_only=unread_only, limit=limit, offset=offset
    )


def mark_my_notification_read(actor: AuthenticatedUser, *, notification_id: UUID) -> dict:
    row = notification_queries.mark_notification_read(notification_id, user_id=actor.id)
    if row is None:
        raise HttpError(404, "Notification not found")
    return row

"""Transactional leave notification & outbox service (portal + email + Slack).

Never performs external network calls inside database transactions and never
includes private leave reasons or decision notes in alerts.
"""

from __future__ import annotations

from uuid import UUID

from ninja.errors import HttpError

from apps.common.authentication import AuthenticatedUser
from apps.hrms.queries import notifications as notification_queries
from apps.hrms.services.leave_rules import BIRTHDAY_LEAVE, DAY_PART_LABELS


def _date_span_label(ctx: dict) -> str:
    from_iso = ctx["from_day"].isoformat()
    to_iso = ctx["to_day"].isoformat()
    if half := DAY_PART_LABELS.get(ctx["day_part"]):
        return f"{from_iso}, {half}"
    return from_iso if from_iso == to_iso else f"{from_iso} to {to_iso}"


def _requested(ctx: dict) -> str:
    if ctx["leave_type"] == BIRTHDAY_LEAVE:
        return "birthday leave"
    return "half a day of leave" if ctx["day_part"] in DAY_PART_LABELS else f"{ctx['days']} working day(s) of leave"


def _notify_copied(ctx: dict, *, created_by: UUID, event: str, exclude: UUID, title: str, subject: str, body: str,
                   metadata: dict) -> None:
    """Portal and Slack only: copied people are already on the main email."""
    link = f"/leave/requests/{ctx['id']}"
    for person in ctx["cc_recipients"]:
        if person["user_id"] == exclude:
            continue
        notification_queries.insert_notification(
            user_id=person["user_id"], kind=f"leave.{event}_cc", title=title, link=link)
        notification_queries.insert_outbox_if_absent(
            dedupe_key=f"leave:{ctx['id']}:{event}:slack:{person['user_id']}",
            created_by=created_by, channel="slack", to_email=person["email"], cc_emails=[],
            subject=subject, body=body, data={**metadata, "link": link, "role": "cc"},
        )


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
        cc_emails=[row["email"] for row in ctx["cc_recipients"]],
        title=f"{ctx['applicant_name']} requested {_requested(ctx)} ({span})",
        link=f"/leave/approvals/{request_id}",
        subject=f"Leave approval needed: {ctx['applicant_name']} ({span})",
        body=f"{ctx['applicant_name']} requested {_requested(ctx)} for {span}.",
        metadata=metadata,
    )

    _notify_copied(
        ctx, created_by=actor_user_id, event="submitted", exclude=ctx["approver_user_id"],
        title=f"CC: {ctx['applicant_name']} requested leave ({span})",
        subject=f"CC: Leave request from {ctx['applicant_name']}",
        body=f"{ctx['applicant_name']} requested {_requested(ctx)} for {span}.",
        metadata=metadata,
    )


def notify_birthday_credited(*, actor_user_id: UUID, request_id: UUID) -> None:
    ctx = notification_queries.get_request_notification_context(request_id)
    if ctx is None:
        return
    day = _date_span_label(ctx)
    _enqueue_portal_and_channels(
        request_id=request_id,
        event="credited",
        created_by=actor_user_id,
        recipient_user_id=ctx["applicant_user_id"],
        recipient_email=ctx["applicant_email"],
        cc_emails=[],
        title=f"Birthday leave credited for {day}",
        link=f"/leave/requests/{request_id}",
        subject=f"Birthday leave credited: {day}",
        body=f"You have your birthday off on {day}. It does not use your leave balance.",
        metadata={"request_id": str(request_id), "event": "credited"},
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
        body=f"{ctx['applicant_name']}'s request for {_requested(ctx)} ({span}) now needs your approval.",
        metadata={"request_id": str(request_id), "event": "reassigned"},
    )


def notify_leave_decision(*, actor_user_id: UUID, request_id: UUID, decision: str) -> None:
    """Notify applicant + chosen CC recipients of approval, rejection, or cancellation."""
    ctx = notification_queries.get_request_notification_context(request_id)
    if ctx is None:
        return

    span = _date_span_label(ctx)
    days = str(ctx["days"])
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
        cc_emails=[row["email"] for row in ctx["cc_recipients"]],
        title=f"Your leave request ({span}) was {decision}",
        link=f"/leave/requests/{request_id}",
        subject=f"Leave request {decision}: {span}",
        body=f"{ctx['applicant_name']}'s request for {_requested(ctx)} ({span}) was {decision}.",
        metadata=metadata,
    )

    _notify_copied(
        ctx, created_by=actor_user_id, event=decision, exclude=ctx["applicant_user_id"],
        title=f"CC: {ctx['applicant_name']}'s leave ({span}) was {decision}",
        subject=f"CC: Leave request {decision}",
        body=f"{ctx['applicant_name']}'s leave request ({span}) was {decision}.",
        metadata=metadata,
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
            body=f"{ctx['applicant_name']}'s request for {_requested(ctx)} ({span}) has been escalated to HR.",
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

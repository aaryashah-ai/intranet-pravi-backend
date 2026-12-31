"""Transactional leave notification & outbox service (portal + email + Slack).

Never performs external network calls inside database transactions and never
includes private leave reasons or decision notes in alerts.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID

from ninja.errors import HttpError

from apps.common.authentication import AuthenticatedUser
from apps.hrms.queries import notifications as notification_queries
from apps.hrms.services.leave_rules import (
    DAY_PART_LABELS, LEAVE_APPROVE_PERMISSION, LEAVE_MANAGE_PERMISSION, SPECIAL_LEAVE_NAMES,
)


def _day(value) -> str:
    return f"{value.day} {value:%b %Y}"


def _number(days: Decimal) -> str:
    return f"{days.normalize():f}"


def _date_span_label(ctx: dict) -> str:
    dates = _day(ctx["from_day"]) + (" (second half)" if ctx["starts_midday"] else "")
    if ctx["to_day"] != ctx["from_day"]:
        dates += f" to {_day(ctx['to_day'])}" + (" (first half)" if ctx["ends_midday"] else "")
    half = DAY_PART_LABELS.get(ctx["day_part"])
    return f"{dates}, {half}" if half else dates


def _details(ctx: dict, *, copied: bool = False) -> list[tuple[str, str]]:
    """The facts shown in an email. Never the reason or the type of leave, which can say something about health or family.

    Unpaid days are only for the applicant and whoever decides, so copied people do not get them.
    """
    rows = [("Employee", ctx["applicant_name"]), ("Dates", _date_span_label(ctx)), ("Working days", _number(ctx["days"]))]
    if ctx["asked_from_day"] is not None:
        rows.insert(1, ("Asked for", _date_span_label({
            "from_day": ctx["asked_from_day"], "to_day": ctx["asked_to_day"], "day_part": None, "starts_midday": False, "ends_midday": False})))
    if ctx["unpaid_days"] and not copied:
        rows.append(("Of these unpaid", _number(ctx["unpaid_days"])))
    return rows


def _unpaid(ctx: dict) -> str:
    """A sentence about unpaid days, only for the applicant and whoever decides."""
    if not ctx["unpaid_days"]:
        return ""
    return f" {_number(ctx['unpaid_days'])} of the {_number(ctx['days'])} working days {'is' if ctx['unpaid_days'] == 1 else 'are'} unpaid." \
        if ctx["unpaid_days"] < ctx["days"] else " All of it is unpaid."


def _requested(ctx: dict) -> str:
    if name := SPECIAL_LEAVE_NAMES.get(ctx["leave_type"]):
        return f"{name} leave"
    return "half a day of leave" if ctx["day_part"] in DAY_PART_LABELS else f"{_number(ctx['days'])} working day{'' if ctx['days'] == 1 else 's'} of leave"


def _notify_copied(ctx: dict, *, created_by: UUID, event: str, exclude: UUID, title: str, subject: str, body: str,
                   metadata: dict, email: bool = False) -> None:
    """Portal, Slack and an email of their own, because the main one has buttons or unpaid days in it."""
    link = f"/leave/requests/{ctx['id']}"
    for person in ctx["cc_recipients"]:
        if person["user_id"] == exclude:
            continue
        notification_queries.insert_notification(
            user_id=person["user_id"], kind=f"leave.{event}_cc", title=title, link=link)
        for channel in ("email", "slack") if email else ("slack",):
            notification_queries.insert_outbox_if_absent(
                dedupe_key=f"leave:{ctx['id']}:{event}:{channel}:{person['user_id']}",
                created_by=created_by, channel=channel, to_email=person["email"], cc_emails=[],
                subject=subject, body=body, data={**metadata, "details": _details(ctx, copied=True), "link": link, "role": "cc"},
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
    key: str = "",
    ctx: dict | None = None,
    asks: bool = False,
) -> None:
    """asks puts Approve and Reject in the email, for the recipient only, so nobody can be copied on it.

    Each message is sent once. key tells apart two of the same event, such as a second withdrawal request."""
    data = {**metadata, "link": link}
    if ctx is not None:
        data["details"] = _details(ctx)
    if asks:
        data["answer_by"] = str(recipient_user_id)
    notification_queries.insert_notification(
        user_id=recipient_user_id,
        kind=f"leave.{event}",
        title=title,
        link=link,
        key=key,
    )
    for channel in ("email", "slack"):
        notification_queries.insert_outbox_if_absent(
            dedupe_key=f"leave:{request_id}:{event}:{channel}:{recipient_user_id}{key}",
            created_by=created_by,
            channel=channel,
            to_email=recipient_email,
            cc_emails=cc_emails if channel == "email" else [],
            subject=subject,
            body=body,
            data=data,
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
        cc_emails=[],
        title=f"{ctx['applicant_name']} requested {_requested(ctx)} ({span})",
        link=f"/leave/approvals/{request_id}",
        subject=f"Leave approval needed: {ctx['applicant_name']} ({span})",
        body=f"{ctx['applicant_name']} requested {_requested(ctx)} for {span}.{_unpaid(ctx)}",
        metadata=metadata,
        ctx=ctx,
        asks=True,
    )

    _notify_copied(
        ctx, created_by=actor_user_id, event="submitted", exclude=ctx["approver_user_id"],
        title=f"CC: {ctx['applicant_name']} requested leave ({span})",
        subject=f"CC: Leave request from {ctx['applicant_name']}",
        body=f"{ctx['applicant_name']} requested {_requested(ctx)} for {span}.",
        metadata=metadata,
        email=True,
    )


def notify_special_day_credited(*, actor_user_id: UUID, request_id: UUID) -> None:
    ctx = notification_queries.get_request_notification_context(request_id)
    if ctx is None:
        return
    day, name = _date_span_label(ctx), SPECIAL_LEAVE_NAMES[ctx["leave_type"]]
    _enqueue_portal_and_channels(
        request_id=request_id,
        event="credited",
        created_by=actor_user_id,
        recipient_user_id=ctx["applicant_user_id"],
        recipient_email=ctx["applicant_email"],
        cc_emails=[],
        title=f"{name.capitalize()} leave credited for {day}",
        link=f"/leave/requests/{request_id}",
        subject=f"{name.capitalize()} leave credited: {day}",
        body=f"You have your {name} off on {day}. It does not use your leave balance.",
        metadata={"request_id": str(request_id), "event": "credited"},
        ctx=ctx,
    )


def notify_special_day_skipped(*, actor_user_id: UUID, employee_id: UUID, leave_type: str, year: int) -> None:
    """Tell HR, once a year, that someone already has leave on their birthday or anniversary. The date stays out of it."""
    person = notification_queries.get_employee_recipient(employee_id)
    if person is None:
        return
    name = SPECIAL_LEAVE_NAMES[leave_type]
    title = f"{person['name']} already has leave on their {name}"
    for hr_user in notification_queries.list_permission_holders(LEAVE_MANAGE_PERMISSION):
        if hr_user["id"] == person["id"]:
            continue
        _enqueue_portal_and_channels(
            request_id=employee_id,
            event="special_day_skipped",
            key=f":{leave_type}:{year}",
            created_by=actor_user_id,
            recipient_user_id=hr_user["id"],
            recipient_email=hr_user["email"],
            cc_emails=[],
            title=title,
            link=f"/leave/config/balances/{employee_id}",
            subject=title,
            body=f"{title}, so their {name} leave for {year} was not credited. "
                 "If they should get it, that leave has to be withdrawn or taken back first.",
            metadata={"employee_id": str(employee_id), "event": "special_day_skipped"},
        )


def notify_leave_reassigned(*, actor_user_id: UUID, request_id: UUID, withdrawal_id: UUID | None = None) -> None:
    """Tell the new approver only. The applicant and copied colleagues have nothing to do."""
    if withdrawal_id is not None:
        return notify_withdrawal_requested(
            actor_user_id=actor_user_id, request_id=request_id, withdrawal_id=withdrawal_id, event="withdrawal_reassigned")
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
        body=f"{ctx['applicant_name']}'s request for {_requested(ctx)} ({span}) now needs your approval.{_unpaid(ctx)}",
        metadata={"request_id": str(request_id), "event": "reassigned"},
        ctx=ctx,
        asks=True,
    )


def notify_leave_decision(*, actor_user_id: UUID, request_id: UUID, decision: str) -> None:
    """Notify applicant + chosen CC recipients of approval, rejection, or cancellation."""
    ctx = notification_queries.get_request_notification_context(request_id)
    if ctx is None:
        return

    span = _date_span_label(ctx)
    days = str(ctx["days"])
    in_part = decision == "approved" and ctx["asked_from_day"] is not None
    answer = "approved in part" if in_part else decision
    rest = " The other days you asked for were not approved. The reason is in the intranet." if in_part else ""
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
        cc_emails=[],
        title=f"Your leave request ({span}) was {answer}",
        link=f"/leave/requests/{request_id}",
        subject=f"Leave request {answer}: {span}",
        body=f"{ctx['applicant_name']}'s request for {_requested(ctx)} ({span}) was {answer}."
             + rest + (_unpaid(ctx) if decision == "approved" else ""),
        metadata=metadata,
        ctx=ctx,
    )

    _notify_copied(
        ctx, created_by=actor_user_id, event=decision, exclude=ctx["applicant_user_id"],
        title=f"CC: {ctx['applicant_name']}'s leave ({span}) was {decision}",
        subject=f"CC: Leave request {decision}",
        body=f"{ctx['applicant_name']}'s leave request ({span}) was {decision}.",
        metadata=metadata,
        email=True,
    )
    if decision == "cancelled" and ctx["approver_user_id"] not in (None, actor_user_id, ctx["applicant_user_id"]):
        # The approver was asked to decide, or had approved. Now there is nothing left for them to plan around.
        _enqueue_portal_and_channels(
            request_id=request_id,
            event=decision,
            created_by=actor_user_id,
            recipient_user_id=ctx["approver_user_id"],
            recipient_email=ctx["approver_email"],
            cc_emails=[],
            title=f"{ctx['applicant_name']}'s leave ({span}) was {decision}",
            link=f"/leave/approvals/{request_id}",
            subject=f"Leave {decision}: {ctx['applicant_name']} ({span})",
            body=f"{ctx['applicant_name']}'s request for {_requested(ctx)} ({span}) was {decision}. You have nothing to do.",
            metadata=metadata,
            ctx=ctx,
        )


def notify_withdrawal_requested(*, actor_user_id: UUID, request_id: UUID, withdrawal_id: UUID,
                                event: str = "withdrawal_requested") -> None:
    """Tell the approver of the withdrawal. The leave stays approved, so copied people have nothing to know yet."""
    ctx = notification_queries.get_request_notification_context(request_id, withdrawal_id)
    if ctx is None:
        return
    span = _date_span_label(ctx)
    _enqueue_portal_and_channels(
        request_id=request_id,
        event=event,
        key=f":{withdrawal_id}",
        created_by=actor_user_id,
        recipient_user_id=ctx["approver_user_id"],
        recipient_email=ctx["approver_email"],
        cc_emails=[],
        title=f"{ctx['applicant_name']} asks to cancel approved leave ({span})",
        link=f"/leave/approvals/{request_id}",
        subject=f"Leave cancellation needs approval: {ctx['applicant_name']} ({span})",
        body=f"{ctx['applicant_name']} asks to cancel {_requested(ctx)} for {span}. The leave stays approved until you decide.",
        metadata={"request_id": str(request_id), "withdrawal_id": str(withdrawal_id), "event": event},
        ctx=ctx,
        asks=True,
    )


def notify_withdrawal_decided(*, actor_user_id: UUID, request_id: UUID, withdrawal_id: UUID, decision: str) -> None:
    """Tell the applicant. Copied people hear only of leave that no longer happens."""
    ctx = notification_queries.get_request_notification_context(request_id, withdrawal_id)
    if ctx is None:
        return
    span, event, approved = _date_span_label(ctx), f"withdrawal_{decision}", decision == "approved"
    metadata = {"request_id": str(request_id), "withdrawal_id": str(withdrawal_id), "event": event}
    _enqueue_portal_and_channels(
        request_id=request_id,
        event=event,
        key=f":{withdrawal_id}",
        created_by=actor_user_id,
        recipient_user_id=ctx["applicant_user_id"],
        recipient_email=ctx["applicant_email"],
        cc_emails=[],
        title=f"Your leave ({span}) was cancelled" if approved else f"Your leave ({span}) stays: the cancellation was rejected",
        link=f"/leave/requests/{request_id}",
        subject=f"Leave cancellation {decision}: {span}",
        body=(f"{ctx['applicant_name']}'s leave ({span}) was cancelled, and {'the paid days' if ctx['unpaid_days'] else 'the days'} went back to the leave balance."
              if approved else f"{ctx['applicant_name']}'s request to cancel leave ({span}) was rejected. The leave stays approved."),
        metadata=metadata,
        ctx=ctx,
    )
    if approved:
        _notify_copied(
            ctx, created_by=actor_user_id, event=event, exclude=ctx["applicant_user_id"],
            title=f"CC: {ctx['applicant_name']}'s leave ({span}) was cancelled",
            subject="CC: Leave cancelled",
            body=f"{ctx['applicant_name']}'s leave ({span}) was cancelled.",
            metadata=metadata,
            email=True,
        )


def notify_days_changed(*, actor_user_id: UUID, employee_id: UUID, entry_id: UUID, days: Decimal) -> None:
    """HR credited or removed days. The reason stays in the list of changes."""
    person = notification_queries.get_employee_recipient(employee_id)
    if person is None:
        return
    amount = f"{abs(days).normalize():f} day{'' if abs(days) == 1 else 's'}"
    what = f"{amount} {'credited to' if days > 0 else 'removed from'} your leave balance"
    _enqueue_portal_and_channels(
        request_id=entry_id,
        event="days_changed",
        key=f":{entry_id}",
        created_by=actor_user_id,
        recipient_user_id=person["id"],
        recipient_email=person["email"],
        cc_emails=[],
        title=what,
        link="/leave/overview",
        subject=what,
        body=f"HR changed your leave balance: {what}.",
        metadata={"entry_id": str(entry_id), "event": "days_changed"},
    )


def notify_leave_escalated(*, actor_user_id: UUID | None, request_id: UUID, withdrawal_id: UUID | None = None) -> None:
    """Notify the people with leave.approve, original manager, and applicant on escalation of a request or a withdrawal."""
    ctx = notification_queries.get_request_notification_context(request_id, withdrawal_id)
    if ctx is None:
        return

    span = _date_span_label(ctx)
    noun = "leave request" if withdrawal_id is None else "leave cancellation"
    event = "escalated" if withdrawal_id is None else "withdrawal_escalated"
    key = "" if withdrawal_id is None else f":{withdrawal_id}"
    days = str(ctx["days"])
    metadata = {
        "request_id": str(request_id),
        "event": event,
        "from_day": ctx["from_day"].isoformat(),
        "to_day": ctx["to_day"].isoformat(),
        "days": days,
    }
    if withdrawal_id is not None:
        metadata["withdrawal_id"] = str(withdrawal_id)

    seen_users: set[UUID] = set()
    for hr_user in notification_queries.list_permission_holders(LEAVE_APPROVE_PERMISSION):
        uid = hr_user["id"]
        if uid == ctx["applicant_user_id"] or uid in seen_users:
            continue
        seen_users.add(uid)
        _enqueue_portal_and_channels(
            request_id=request_id,
            event=event,
            key=key,
            created_by=actor_user_id,
            recipient_user_id=uid,
            recipient_email=hr_user["email"],
            cc_emails=[],
            title=f"Escalated {noun}: {ctx['applicant_name']} ({span})",
            link=f"/leave/approvals/{request_id}",
            subject=f"Escalated {noun} needs a decision: {ctx['applicant_name']} ({span})",
            body=f"{ctx['applicant_name']}'s {noun} ({span}, {_requested(ctx)}) has been escalated to HR.{_unpaid(ctx)}",
            metadata=metadata,
            ctx=ctx,
            asks=True,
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
            event=event,
            key=key,
            created_by=actor_user_id,
            recipient_user_id=uid,
            recipient_email=email,
            cc_emails=[],
            title=f"{noun.capitalize()} ({span}) escalated to HR",
            link=link,
            subject=f"{noun.capitalize()} escalated to HR: {ctx['applicant_name']} ({span})",
            body=f"{noun.capitalize()} for {ctx['applicant_name']} ({span}) has been escalated to HR.",
            metadata=metadata,
            ctx=ctx,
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

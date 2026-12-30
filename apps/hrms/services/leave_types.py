"""Leave types next to ordinary leave, birthdays and anniversaries.

Each has its own number of days, schedule and balance, and is requested and approved like ordinary leave.
"""
from __future__ import annotations

from datetime import timedelta
from uuid import UUID

from ninja.errors import HttpError

from apps.common.authentication import AuthenticatedUser
from apps.common.authorization import has_permission
from apps.common.services.actors import current_actor
from apps.common.services.audit import audited_transaction, record_event
from apps.hrms.queries import leave_types as queries
from apps.hrms.services.accrual import run_leave_credit
from apps.hrms.services.leave_rules import (
    LEAVE_MANAGE_PERMISSION,
    LEAVE_TYPES_PERMISSION,
    SPECIAL_LEAVE_NAMES,
    period_bounds,
    period_for_date,
    today_ist,
)
from apps.people.services.team_settings import check_days, plain, policy_view, record_change, schedule_changes

FIXED_NAMES = {"leave", "unpaid leave", *SPECIAL_LEAVE_NAMES.values()}


def _check_access(actor: AuthenticatedUser, *keys: str) -> None:
    # Read again inside the transaction, so access removed a moment ago no longer counts.
    now = current_actor(actor)
    if not any(has_permission(now, key) for key in keys):
        raise HttpError(403, "Permission denied")


def _clean_name(name: str, *, except_id: UUID | None = None) -> str:
    cleaned = " ".join(name.split())
    if not cleaned:
        raise HttpError(400, "A leave type needs a name")
    if cleaned.lower() in FIXED_NAMES or queries.name_in_use(cleaned, except_id=except_id):
        raise HttpError(409, f"There is already a leave type called {cleaned}")
    return cleaned


def _found(type_id: UUID, *, lock: bool = False) -> dict:
    row = queries.get_type(type_id, lock=lock)
    if row is None or not row["is_active"]:
        raise HttpError(404, "Leave type not found")
    return row


def list_types() -> list[dict]:
    return [policy_view(row) for row in queries.list_types()]


def requestable(type_id: UUID | None) -> dict | None:
    """The type someone asks for. None is ordinary leave."""
    return None if type_id is None else _found(type_id)


@audited_transaction
def create_type(actor: AuthenticatedUser, *, name: str, leave_days: float, leave_every: str, leave_credit_day: int,
                leave_carry_limit: int, starts: str) -> dict:
    """With starts='now' everyone gets the days of the current period at once, otherwise with the next period."""
    _check_access(actor, LEAVE_TYPES_PERMISSION)
    cleaned = _clean_name(name)
    check_days(leave_days, leave_every)
    period = period_for_date(leave_every, today_ist())
    first, last = period_bounds(period)
    created = queries.insert_type(
        name=cleaned, leave_days=leave_days, leave_every=leave_every, leave_credit_day=leave_credit_day,
        leave_carry_limit=leave_carry_limit, starts_on=first if starts == "now" else last + timedelta(days=1),
        created_by=actor.id)
    record_event(actor_id=actor.id, action="leave_type.created", entity="leave_types", entity_id=created["id"], old_value={},
                 new_value={field: plain(created[field]) for field in (
                     "name", "leave_days", "leave_every", "leave_credit_day", "leave_carry_limit", "starts_on")})
    if starts == "now":
        run_leave_credit(actor, period=period, leave_type_id=created["id"], early=True)
    return policy_view(created)


@audited_transaction
def patch_type(actor: AuthenticatedUser, type_id: UUID, changes: dict) -> dict:
    """The numbers belong to the leave policy, so whoever changes that changes them too."""
    _check_access(actor, *((LEAVE_TYPES_PERMISSION,) if "name" in changes else (LEAVE_TYPES_PERMISSION, LEAVE_MANAGE_PERMISSION)))
    old = _found(type_id, lock=True)
    if any(value is None for value in changes.values()):
        raise HttpError(400, "A leave type needs a value for each of these")
    if "name" in changes:
        changes = {**changes, "name": _clean_name(changes["name"], except_id=type_id)}
    new = {**old, **changes}
    if "leave_days" in changes or "leave_every" in changes:
        new.update(schedule_changes(old, changes, teams_follow=False))
    if new != old:
        queries.save_type(type_id, new)
        record_change(actor, entity="leave_types", entity_id=type_id, old=old, new=new)
    return policy_view(new)


@audited_transaction
def remove_type(actor: AuthenticatedUser, type_id: UUID) -> None:
    """Nobody can ask for it or gets days for it any more. Earlier requests stay, and waiting ones are still decided."""
    _check_access(actor, LEAVE_TYPES_PERMISSION)
    old = _found(type_id, lock=True)
    queries.save_type(type_id, {**old, "is_active": False})
    record_event(actor_id=actor.id, action="leave_type.removed", entity="leave_types", entity_id=type_id,
                 old_value={"name": old["name"], "is_active": True}, new_value={"is_active": False})

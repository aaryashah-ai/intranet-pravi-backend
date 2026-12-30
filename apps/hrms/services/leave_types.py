"""Leave types next to ordinary leave.

Each has its own number of days, schedule and balance, and is requested and approved like ordinary leave. Birthday and
wedding anniversary can also be given on the date itself, see special_days.py. Every type can be removed. Ordinary leave,
birthday and wedding anniversary can be brought back.
"""
from __future__ import annotations

from datetime import date, timedelta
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
    given_on_date,
    period_bounds,
    period_for_date,
    today_ist,
)
from apps.people.queries import team_settings as settings_queries
from apps.people.services.common import write_transaction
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
    if cleaned.lower() in FIXED_NAMES:
        raise HttpError(409, f"{cleaned} is the name of a standard leave type")
    if queries.name_in_use(cleaned, except_id=except_id):
        raise HttpError(409, f"There is already a leave type called {cleaned}")
    return cleaned


def _found(type_id: UUID, *, lock: bool = False) -> dict:
    row = queries.get_type(type_id, lock=lock)
    if row is None or not row["is_active"]:
        raise HttpError(404, "Leave type not found")
    return row


def list_types() -> list[dict]:
    return [policy_view(row) for row in queries.list_types()]


def list_removed() -> list[dict]:
    """Birthday or wedding anniversary, when it was removed. Other removed types are added again as new ones."""
    return [policy_view(row) for row in queries.list_special(active=False)]


def list_with_balance() -> list[dict]:
    """The types that people have a balance of and can ask for now."""
    year = today_ist().year
    return [row for row in queries.list_types() if not given_on_date(row, year)]


def requestable(type_id: UUID | None) -> dict | None:
    """The type someone asks for. None is ordinary leave."""
    if type_id is None:
        if not settings_queries.get_company()["leave_is_active"]:
            raise HttpError(400, "Choose a leave type")
        return None
    found = _found(type_id)
    if given_on_date(found, today_ist().year):
        raise HttpError(400, f"{found['name']} leave is given on the date itself, so nobody asks for it")
    return found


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
    if old["special"] is None and "on_date" in changes:
        raise HttpError(400, "Only birthday and wedding anniversary can be given on the date itself")
    if "name" in changes:
        if old["special"] is not None:
            raise HttpError(400, "This leave type keeps its name")
        changes = {**changes, "name": _clean_name(changes["name"], except_id=type_id)}
    year = today_ist().year
    on_date_now = given_on_date(old, year)
    new = {**old, **changes}
    if new["on_date"] != old["on_date"]:
        # What was given this year stays, so the other way starts with the next year.
        new["starts_on"] = date(year if new["on_date"] == on_date_now else year + 1, 1, 1)
    if "leave_days" in changes or "leave_every" in changes:
        if on_date_now:  # Nothing was credited by the old numbers.
            check_days(new["leave_days"], new["leave_every"])
            new.update(leave_next_days=None, leave_next_every=None, leave_next_from=None)
        else:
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


@audited_transaction
def restore_type(actor: AuthenticatedUser, type_id: UUID) -> dict:
    """Bring back birthday or wedding anniversary, with the numbers and balances it had."""
    _check_access(actor, LEAVE_TYPES_PERMISSION)
    old = queries.get_type(type_id, lock=True)
    if old is None or old["special"] is None or old["is_active"]:
        raise HttpError(404, "Leave type not found")
    new = {**old, "is_active": True}
    queries.save_type(type_id, new)
    record_event(actor_id=actor.id, action="leave_type.restored", entity="leave_types", entity_id=type_id,
                 old_value={"is_active": False}, new_value={"name": old["name"], "is_active": True})
    return policy_view(new)


@write_transaction
def switch_ordinary(actor: AuthenticatedUser, *, active: bool) -> dict:
    """Remove ordinary leave, or bring it back with the numbers and balances it had."""
    _check_access(actor, LEAVE_TYPES_PERMISSION)
    old = settings_queries.get_company()
    new = {**old, "leave_is_active": active}
    if new != old:
        settings_queries.save_company(new, actor.id)
        record_change(actor, entity="settings", entity_id=old["id"], old=old, new=new)
    return policy_view(new)

"""Holiday calendar service with holidays.manage authorization and audit logging."""

from __future__ import annotations

from datetime import date
from uuid import UUID

from ninja.errors import HttpError

from apps.common.authentication import AuthenticatedUser
from apps.common.authorization import require_permission
from apps.common.services.audit import audited_transaction, record_event
from apps.hrms.queries import holidays as holiday_queries
from apps.hrms.services.leave_rules import HOLIDAYS_MANAGE_PERMISSION, today_ist


def list_holidays(*, year: int | None = None, from_day: date | None = None, to_day: date | None = None) -> list[dict]:
    if from_day is not None and to_day is not None and to_day < from_day:
        raise HttpError(400, "to_day cannot be earlier than from_day")
    return holiday_queries.list_holidays(year=year, from_day=from_day, to_day=to_day)


def require_open_year(day: date) -> None:
    """Holidays are planned for this year and the next. Saved holidays of other years stay as they are."""
    year = today_ist().year
    if day.year not in (year, year + 1):
        raise HttpError(400, f"Choose a date in {year} or {year + 1}")


@audited_transaction
def create_holiday(actor: AuthenticatedUser, *, day: date, name: str) -> dict:
    require_permission(actor, HOLIDAYS_MANAGE_PERMISSION)
    cleaned_name = name.strip()
    if not cleaned_name:
        raise HttpError(400, "Holiday name is required")
    require_open_year(day)

    if holiday_queries.get_holiday_by_day(day) is not None:
        raise HttpError(409, "A holiday already exists on this date")

    created = holiday_queries.insert_holiday(day=day, name=cleaned_name)
    record_event(
        actor_id=actor.id,
        action="holiday.created",
        entity="holidays",
        entity_id=created["id"],
        old_value={},
        new_value={"day": created["day"].isoformat()},
    )
    return created


@audited_transaction
def update_holiday(actor: AuthenticatedUser, *, holiday_id: UUID, day: date, name: str) -> dict:
    require_permission(actor, HOLIDAYS_MANAGE_PERMISSION)
    cleaned_name = name.strip()
    if not cleaned_name:
        raise HttpError(400, "Holiday name is required")

    existing = holiday_queries.get_holiday_by_id(holiday_id)
    if existing is None:
        raise HttpError(404, "Holiday not found")

    if existing["day"] != day:
        require_open_year(day)
        if holiday_queries.get_holiday_by_day(day) is not None:
            raise HttpError(409, "Another holiday already exists on this date")

    updated = holiday_queries.update_holiday(holiday_id=holiday_id, day=day, name=cleaned_name)
    if updated is None:
        raise HttpError(404, "Holiday not found")

    record_event(
        actor_id=actor.id,
        action="holiday.updated",
        entity="holidays",
        entity_id=holiday_id,
        old_value={"day": existing["day"].isoformat()},
        new_value={"day": updated["day"].isoformat()},
    )
    return updated


@audited_transaction
def delete_holiday(actor: AuthenticatedUser, *, holiday_id: UUID) -> None:
    require_permission(actor, HOLIDAYS_MANAGE_PERMISSION)
    deleted = holiday_queries.delete_holiday(holiday_id)
    if deleted is None:
        raise HttpError(404, "Holiday not found")

    record_event(
        actor_id=actor.id,
        action="holiday.deleted",
        entity="holidays",
        entity_id=holiday_id,
        old_value={"day": deleted["day"].isoformat()},
        new_value={},
    )

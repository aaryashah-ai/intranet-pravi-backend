from functools import wraps
from uuid import UUID
from zoneinfo import ZoneInfo

from django.db import IntegrityError, transaction
from django.utils import timezone
from ninja.errors import HttpError

from apps.common.db.locks import lock_audit_chain, lock_people_graph
from apps.common.services.audit import record_event


def write_transaction(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        try:
            with transaction.atomic():
                lock_audit_chain()
                lock_people_graph()
                return function(*args, **kwargs)
        except IntegrityError as exc:
            code = getattr(exc.__cause__, "sqlstate", "")
            if code == "23505":
                raise HttpError(409, "A record with these unique details already exists") from exc
            if code == "23503":
                raise HttpError(409, "A referenced record is missing or still in use") from exc
            raise HttpError(400, "The record violates a database rule") from exc
    return wrapped


def today():
    return timezone.localdate(timezone=ZoneInfo("Asia/Kolkata"))


def found(row, label):
    if row is None:
        raise HttpError(404, f"{label} not found")
    return row


def nonnull(values, fields):
    for field in fields:
        if field in values and values[field] is None:
            raise HttpError(400, f"{field} cannot be null")


def audit_change(actor, *, entity, entity_id, old, new):
    changed = sorted(field for field in new if old.get(field) != new[field])
    if not changed and old:
        return
    safe_fields = {"role", "custom_role_id", "is_active", "head_id", "manager_id", "department_id", "team_id",
                   "parent_team_id", "meeting_provider", "leave_group"}

    def safe(values):
        return {field: str(values.get(field)) if isinstance(values.get(field), UUID) else values.get(field)
                for field in changed if field in safe_fields}

    record_event(actor_id=actor.id, action=f"{entity}.{'updated' if old else 'created'}",
                 entity=entity, entity_id=entity_id,
                 old_value={"values": safe(old)} if old else {},
                 new_value={"values": safe(new), "changed_fields": changed})

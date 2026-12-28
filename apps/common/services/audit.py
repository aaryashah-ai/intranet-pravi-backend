"""Write audit metadata inside the caller's transaction. Never pass personal data."""

import json
from uuid import UUID

from apps.common.db.queries import execute


def record_event(*, actor_id: UUID | None, action: str, entity: str, entity_id: UUID,
                 old_value: dict, new_value: dict) -> None:
    execute(
        """
        INSERT INTO audit_events (actor_id, action, entity, entity_id, old_value, new_value)
        VALUES (%s, %s, %s, %s, %s::jsonb, %s::jsonb)
        """,
        (actor_id, action, entity, str(entity_id), json.dumps(old_value), json.dumps(new_value)),
    )

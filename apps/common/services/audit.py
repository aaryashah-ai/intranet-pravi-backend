"""Write audit metadata inside the caller's transaction. Never pass personal data.

Each event stores an HMAC over its own content and the previous event's hash. Editing, removing or
reordering stored events breaks the chain; verify_audit_chain reports where.
"""

import hashlib
import hmac
import json
from datetime import UTC, datetime
from functools import wraps
from uuid import UUID, uuid4

from django.db import transaction

from apps.common.db.locks import lock_audit_chain
from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.security.keys import key_ring

CHAIN_STARTED = "audit.chain_started"
FIELDS = "id, actor_id, action, entity, entity_id, old_value, new_value, at"


def audited_transaction(function):
    """Use instead of transaction.atomic for anything that records an audit event."""
    @wraps(function)
    def wrapped(*args, **kwargs):
        with transaction.atomic():
            lock_audit_chain()
            return function(*args, **kwargs)
    return wrapped


def canonical(event: dict, *, seq: int | None = None, prev_hash: str = "") -> bytes:
    """One unambiguous form. PostgreSQL reorders stored JSON, so never hash its raw text."""
    def value(name):
        stored = event[name]
        return json.loads(stored) if isinstance(stored, str) else stored

    return json.dumps({
        "seq": seq, "prev": prev_hash, "id": str(event["id"]),
        "actor": str(event["actor_id"]) if event["actor_id"] else None,
        "action": event["action"], "entity": event["entity"], "entity_id": event["entity_id"],
        "old": value("old_value"), "new": value("new_value"),
        "at": event["at"].astimezone(UTC).isoformat(),
    }, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def event_hash(event: dict, *, seq: int, prev_hash: str, key: bytes) -> str:
    return hmac.new(key, canonical(event, seq=seq, prev_hash=prev_hash), hashlib.sha256).hexdigest()


def unchained_digest() -> tuple[int, str]:
    """Summarize events written before chaining began, or by code that bypasses record_event."""
    digest, count, last = hashlib.sha256(), 0, UUID(int=0)
    while rows := fetch_all(f"SELECT {FIELDS} FROM audit_events WHERE chain_seq IS NULL AND id > %s ORDER BY id LIMIT 1000", (last,)):
        for row in rows:
            digest.update(canonical(row) + b"\n")
        count, last = count + len(rows), rows[-1]["id"]
    return count, digest.hexdigest()


def chain_head() -> dict | None:
    return fetch_one("""SELECT chain_seq, event_hash FROM audit_events WHERE chain_seq IS NOT NULL
        ORDER BY chain_seq DESC LIMIT 1""")


def _append(head: dict | None, **values) -> dict:
    version, key = next(iter(key_ring("AUDIT_HMAC_KEYS").items()))
    event = {"id": uuid4(), "at": datetime.now(UTC), **values}
    seq, prev_hash = (head["chain_seq"] + 1, head["event_hash"]) if head else (1, "")
    current = event_hash(event, seq=seq, prev_hash=prev_hash, key=key)
    execute(
        f"""
        INSERT INTO audit_events ({FIELDS}, chain_seq, prev_hash, event_hash, hash_key_version)
        VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, %s, %s, %s)
        """,
        (event["id"], event["actor_id"], event["action"], event["entity"], event["entity_id"],
         json.dumps(event["old_value"]), json.dumps(event["new_value"]), event["at"],
         seq, prev_hash, current, version),
    )
    return {"chain_seq": seq, "event_hash": current}


@audited_transaction
def record_event(*, actor_id: UUID | None, action: str, entity: str, entity_id: UUID,
                 old_value: dict, new_value: dict) -> None:
    head = chain_head()
    if head is None:
        count, digest = unchained_digest()
        if count:
            head = _append(None, actor_id=None, action=CHAIN_STARTED, entity="audit_events", entity_id="chain",
                           old_value={}, new_value={"earlier_events": count, "earlier_sha256": digest})
    _append(head, actor_id=actor_id, action=action, entity=entity, entity_id=str(entity_id),
            old_value=old_value, new_value=new_value)

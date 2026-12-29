"""Transaction locks. Always take them in this order: audit chain, people graph, then table rows."""

from .queries import execute


def lock_audit_chain() -> None:
    # Audit events form one hash chain, so audited transactions run one at a time. Taking this
    # after a row lock can deadlock with another audited transaction that needs the same row.
    execute("SELECT pg_advisory_xact_lock(%s)", (7755125,))


def lock_people_graph() -> None:
    # Serialize infrequent organization writes so concurrent reparenting cannot create
    # a reporting cycle. All callers must already be inside transaction.atomic().
    execute("SELECT pg_advisory_xact_lock(%s)", (7755124,))

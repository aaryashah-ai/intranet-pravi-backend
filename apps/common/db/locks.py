"""Transaction locks shared by account and organization mutations."""

from .queries import execute


def lock_people_graph() -> None:
    # Serialize infrequent organization writes so concurrent reparenting cannot create
    # a reporting cycle. All callers must already be inside transaction.atomic().
    execute("SELECT pg_advisory_xact_lock(%s)", (7755124,))

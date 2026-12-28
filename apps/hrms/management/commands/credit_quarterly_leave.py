"""Management command to idempotently credit quarterly leave (YYYY-Qn)."""

from uuid import UUID

from django.core.management.base import BaseCommand, CommandError

from apps.common.db.queries import fetch_one
from apps.hrms.services.accrual import run_quarterly_credit


def _resolve_system_actor_id(raw_actor_id: str | None) -> UUID:
    if raw_actor_id:
        try:
            return UUID(raw_actor_id)
        except ValueError as exc:
            raise CommandError(f"Invalid --actor-user-id: {raw_actor_id}") from exc
    row = fetch_one(
        """
        SELECT id
        FROM users
        WHERE is_active = TRUE
          AND role IN ('super_admin', 'hr')
        ORDER BY (role = 'super_admin') DESC, created_at ASC
        LIMIT 1
        """
    )
    if row is None:
        raise CommandError("No active super_admin or hr user found; pass --actor-user-id")
    return row["id"]


class _SystemActor:
    def __init__(self, user_id: UUID):
        self.id = user_id
        self.email = ""
        self.name = "System Job"
        self.role = "super_admin"
        self.permissions = frozenset({"leave.manage"})


class Command(BaseCommand):
    help = "Idempotently credit quarterly leave for eligible employees (e.g. --period 2026-Q1)."

    def add_arguments(self, parser) -> None:
        parser.add_argument("--period", required=True, help="Quarter period in YYYY-Qn format.")
        parser.add_argument("--actor-user-id", required=False, help="Audit actor user UUID.")

    def handle(self, *args, **options) -> None:
        actor = _SystemActor(_resolve_system_actor_id(options.get("actor_user_id")))
        result = run_quarterly_credit(actor, period=options["period"], require_authz=False)
        self.stdout.write(
            self.style.SUCCESS(
                f"Period {result.period}: processed={result.processed_employees}, "
                f"created={result.created_entries}, skipped={result.skipped_entries}"
            )
        )

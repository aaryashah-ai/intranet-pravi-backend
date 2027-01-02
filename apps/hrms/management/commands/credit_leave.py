"""Management command to idempotently credit leave days."""

from uuid import UUID

from django.core.management.base import BaseCommand, CommandError

from apps.common import permissions as P
from apps.common.db.queries import fetch_one
from apps.hrms.services.accrual import credit_due, run_leave_credit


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
        self.permissions = frozenset({P.BALANCES_UPDATE})


class Command(BaseCommand):
    help = "Credit the leave of every type that is given today. --period 2027-Q2 credits ordinary leave for one period."

    def add_arguments(self, parser) -> None:
        parser.add_argument("--period", help="One period: 2027-04, 2027-Q2, 2027-H1 or 2027.")
        parser.add_argument("--actor-user-id", required=False, help="Audit actor user UUID.")

    def handle(self, *args, **options) -> None:
        actor = _SystemActor(_resolve_system_actor_id(options.get("actor_user_id")))
        if options["period"]:
            results = [run_leave_credit(actor, period=options["period"], require_authz=False)]
        else:
            results = credit_due(actor)
        for result in results:
            self.stdout.write(self.style.SUCCESS(
                f"Period {result.period}: processed={result.processed_employees}, "
                f"created={result.created_entries}, skipped={result.skipped_entries}"))
        if not results:
            self.stdout.write("No leave is given today")

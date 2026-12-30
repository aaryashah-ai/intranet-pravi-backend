"""Management command to idempotently credit leave days."""

from datetime import datetime
from uuid import UUID

from django.core.management.base import BaseCommand, CommandError

from apps.common.db.queries import fetch_one
from apps.hrms.services.accrual import period_starting, run_leave_credit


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
    help = "Credit leave to everyone who has not had it yet: --month 2027-04, or --period 2027-Q2."

    def add_arguments(self, parser) -> None:
        which = parser.add_mutually_exclusive_group(required=True)
        which.add_argument("--month", help="Credit whatever starts in this month (YYYY-MM). Nothing may start in it.")
        which.add_argument("--period", help="One period: 2027-04, 2027-Q2, 2027-H1 or 2027.")
        parser.add_argument("--actor-user-id", required=False, help="Audit actor user UUID.")

    def handle(self, *args, **options) -> None:
        actor = _SystemActor(_resolve_system_actor_id(options.get("actor_user_id")))
        period = options["period"]
        if options["month"]:
            try:
                period = period_starting(datetime.strptime(options["month"], "%Y-%m").date())
            except ValueError as exc:
                raise CommandError("Write the month as YYYY-MM") from exc
        if period is None:
            self.stdout.write(f"No leave is given in {options['month']}")
            return
        result = run_leave_credit(actor, period=period, require_authz=False)
        self.stdout.write(
            self.style.SUCCESS(
                f"Period {result.period}: processed={result.processed_employees}, "
                f"created={result.created_entries}, skipped={result.skipped_entries}"
            )
        )

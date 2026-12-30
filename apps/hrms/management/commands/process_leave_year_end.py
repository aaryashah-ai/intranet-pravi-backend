"""Management command to run idempotent year-end expiry (and optional Q1 credit)."""

from uuid import UUID

from django.core.management.base import BaseCommand, CommandError

from apps.hrms.management.commands.credit_leave import _SystemActor, _resolve_system_actor_id
from apps.hrms.services.accrual import run_year_end_expiry, run_year_start_rollover


class Command(BaseCommand):
    help = "Run idempotent year-end carry-forward expiry (expiry runs before Q1 credit)."

    def add_arguments(self, parser) -> None:
        parser.add_argument("--year", type=int, required=True, help="Closing leave year (YYYY).")
        parser.add_argument(
            "--with-q1",
            action="store_true",
            help="Also credit (year + 1)-Q1 immediately after expiry.",
        )
        parser.add_argument("--actor-user-id", required=False, help="Audit actor user UUID.")

    def handle(self, *args, **options) -> None:
        actor_id: UUID = _resolve_system_actor_id(options.get("actor_user_id"))
        actor = _SystemActor(actor_id)
        closing_year: int = options["year"]
        if closing_year < 2000 or closing_year > 2100:
            raise CommandError("Year must be between 2000 and 2100")

        if options["with_q1"]:
            expiry_res, q1_res = run_year_start_rollover(actor, closing_year=closing_year, require_authz=False)
            self.stdout.write(
                self.style.SUCCESS(
                    f"Year {expiry_res.period} expiry: created={expiry_res.created_entries}, "
                    f"skipped={expiry_res.skipped_entries} | "
                    + (f"{q1_res.period} credit: created={q1_res.created_entries}, skipped={q1_res.skipped_entries}"
                       if q1_res else "leave is credited later this month")
                )
            )
            return

        expiry_res = run_year_end_expiry(actor, year=closing_year, require_authz=False)
        self.stdout.write(
            self.style.SUCCESS(
                f"Year {expiry_res.period} expiry: processed={expiry_res.processed_employees}, "
                f"created={expiry_res.created_entries}, skipped={expiry_res.skipped_entries}"
            )
        )

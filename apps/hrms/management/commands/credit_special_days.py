"""Management command to credit birthday and wedding anniversary days that are still to come this year."""

from django.core.management.base import BaseCommand, CommandError

from apps.hrms.management.commands.credit_leave import _resolve_system_actor_id, _SystemActor
from apps.hrms.services.special_days import credit_upcoming_days


class Command(BaseCommand):
    help = "Credit this year's coming birthday and wedding anniversary days. Safe to run again."

    def add_arguments(self, parser) -> None:
        parser.add_argument("--actor-user-id", required=False, help="Audit actor user UUID.")

    def handle(self, *args, **options) -> None:
        result = credit_upcoming_days(_SystemActor(_resolve_system_actor_id(options.get("actor_user_id"))))
        self.stdout.write(self.style.SUCCESS(
            f"Birthday and anniversary days: credited={result.credited}, already on leave={result.skipped_for_leave}"))
        if result.failed:
            raise CommandError(f"{result.failed} people could not be credited; see the log")

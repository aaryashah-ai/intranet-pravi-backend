"""Management command to escalate pending leave requests past SLA or with away managers."""

from django.core.management.base import BaseCommand

from apps.hrms.management.commands.credit_quarterly_leave import _resolve_system_actor_id
from apps.hrms.services.escalation import run_escalation_sweep


class Command(BaseCommand):
    help = "Escalate pending leave requests when manager is away or SLA working days elapsed."

    def add_arguments(self, parser) -> None:
        parser.add_argument("--actor-user-id", required=False, help="Audit actor user UUID.")

    def handle(self, *args, **options) -> None:
        actor_id = _resolve_system_actor_id(options.get("actor_user_id"))
        result = run_escalation_sweep(actor_user_id=actor_id)
        self.stdout.write(
            self.style.SUCCESS(
                f"Escalation sweep: checked={result.checked_count}, escalated={result.escalated_count}"
            )
        )

"""Offline initial account setup; this command never creates a password or HTTP bypass."""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction

from apps.common.db.locks import lock_audit_chain
from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.services.audit import record_event


class Command(BaseCommand):
    help = "Provision the first super admin for subsequent company Google sign-in."

    def add_arguments(self, parser):
        parser.add_argument("--email", required=True)
        parser.add_argument("--name", required=True)

    def handle(self, *args, **options):
        email = options["email"].strip().lower()
        name = options["name"].strip()
        try:
            validate_email(email)
        except ValidationError as exc:
            raise CommandError("Supply a valid company email") from exc
        if (not name or email.rsplit("@", 1)[-1] not in settings.GOOGLE_ALLOWED_DOMAINS
                or email.rsplit("@", 1)[-1] in {"gmail.com", "googlemail.com"}):
            raise CommandError("Set the company domain and supply a name and matching email")
        try:
            with transaction.atomic():
                lock_audit_chain()
                execute("SELECT pg_advisory_xact_lock(%s)", (7755123,))
                if fetch_one("SELECT id FROM users WHERE role = 'super_admin' AND is_active = TRUE LIMIT 1"):
                    raise CommandError("An active super admin already exists; use normal account administration")
                user = fetch_one(
                    "INSERT INTO users (email, name, role) VALUES (%s, %s, 'super_admin') RETURNING id",
                    (email, name),
                )
                execute(
                    """INSERT INTO user_permissions (user_id, permission_id, granted_by)
                    SELECT %s, id, %s FROM permissions WHERE default_roles ? 'super_admin'""",
                    (user["id"], user["id"]),
                )
                record_event(actor_id=user["id"], action="account.bootstrapped", entity="users",
                             entity_id=user["id"], old_value={}, new_value={"role": "super_admin"})
                for permission in fetch_all(
                    "SELECT key FROM permissions WHERE default_roles ? 'super_admin'",
                ):
                    record_event(actor_id=user["id"], action="permission.granted", entity="users",
                                 entity_id=user["id"], old_value={"permission": permission["key"], "enabled": False},
                                 new_value={"permission": permission["key"], "enabled": True})
        except IntegrityError as exc:
            raise CommandError("An account with that email already exists; no changes made") from exc
        self.stdout.write(self.style.SUCCESS("Initial super admin provisioned. Sign in with Google."))

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.recruitment.queries import retention


class Command(BaseCommand):
    help = 'Remove recipient, subject and body from old sent and failed messages; schedule daily.'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true')

    @transaction.atomic
    def handle(self, *args, **options):
        sent, failed = settings.OUTBOX_SENT_RETENTION_DAYS, settings.OUTBOX_FAILED_RETENTION_DAYS
        if sent < 1 or failed < 1:
            raise CommandError('Outbox retention periods must be at least one day')
        if options['dry_run']:
            self.stdout.write(f'Would redact {retention.expired_messages(sent, failed)} messages.')
        else:
            self.stdout.write(f'Redacted {retention.redact_messages(sent, failed)} messages.')
        stale = retention.stale_queued(sent)
        if stale:
            self.stderr.write(f'{stale} messages have been queued for over {sent} days. They are never redacted '
                              'while queued; check delivery.')

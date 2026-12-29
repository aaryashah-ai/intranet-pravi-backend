from django.core.management.base import BaseCommand, CommandError

from apps.common.security import backfill
from apps.common.security.crypto import DecryptionError


class Command(BaseCommand):
    help = 'Encrypt older plaintext rows and move rows to the newest key. Safe to stop and run again.'

    def add_arguments(self, parser):
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument('--dry-run', action='store_true', help='Count the rows that need work.')
        mode.add_argument('--verify', action='store_true', help='Check that every stored value can be read.')
        mode.add_argument('--rebuild-blind-index', action='store_true',
                          help='Recalculate lookup hashes after changing PII_BLIND_INDEX_KEY. Stop the web app first.')

    def handle(self, *args, **options):
        try:
            if options['dry_run']:
                self.report('need encryption', backfill.pending())
                return
            if not options['verify']:
                self.report('encrypted', backfill.encrypt_all(options['rebuild_blind_index']))
            self.report('verified', backfill.verify_all())
        except (DecryptionError, RuntimeError) as exc:
            raise CommandError(str(exc)) from exc
        remaining = sum(backfill.pending().values())
        if remaining:
            raise CommandError(f'{remaining} rows are still plaintext or use an older key. Run this command again')
        self.stdout.write(self.style.SUCCESS('Every row is encrypted with the active key and readable.'))

    def report(self, label, counts):
        for table, count in counts.items():
            self.stdout.write(f'{table}: {count} {label}')

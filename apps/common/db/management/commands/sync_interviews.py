from django.core.management.base import BaseCommand, CommandError
from apps.recruitment.integrations import google_calendar
from apps.recruitment.services.interview_sync import sync_pending


class Command(BaseCommand):
    help = 'Create, move and cancel calendar events and Meet/Zoom links for interviews; schedule every minute.'

    def add_arguments(self, parser):
        parser.add_argument('--limit', type=int, default=50)

    def handle(self, *args, **options):
        if not 1 <= options['limit'] <= 500:
            raise CommandError('Limit must be between 1 and 500')
        if not google_calendar.configured():
            raise CommandError('Set the GOOGLE_CALENDAR_* values first; interviews stay pending until then')
        synced, failed = sync_pending(options['limit'])
        self.stdout.write(f'Synced {synced} interviews; {failed} attempts failed.')

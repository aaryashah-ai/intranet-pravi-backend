from django.core.management.base import BaseCommand, CommandError

from apps.common.services.delivery import send_pending, senders


class Command(BaseCommand):
    help = 'Send queued email and Slack messages; schedule every minute.'

    def add_arguments(self, parser):
        parser.add_argument('--limit', type=int, default=50, help='Most messages to send for each channel.')

    def handle(self, *args, **options):
        if not 1 <= options['limit'] <= 500:
            raise CommandError('Limit must be between 1 and 500')
        if not senders():
            self.stdout.write('Email and Slack are not set up, so messages stay queued.')
            return
        counts = send_pending(options['limit'])
        self.stdout.write('Sent {sent}, postponed {postponed}, failed {failed}.'.format(**counts))

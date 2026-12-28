from django.core.management.base import BaseCommand, CommandError
from apps.recruitment.services.workflow import remind_overdue


class Command(BaseCommand):
    help = 'Queue one portal/email reminder per late pending review; no external sends.'

    def add_arguments(self, parser):
        parser.add_argument('--limit', type=int, default=100)

    def handle(self, *args, **options):
        if not 1 <= options['limit'] <= 1000:
            raise CommandError('Limit must be between 1 and 1000')
        self.stdout.write(f"Queued overdue reminders for {remind_overdue(options['limit'])} reviews.")

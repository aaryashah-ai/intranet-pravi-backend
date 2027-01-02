from django.core.management.base import BaseCommand
from apps.recruitment.services.interviews import alert_admins, remind_missing


class Command(BaseCommand):
    help = 'Queue one missing-feedback digest per interviewer per Kolkata working day, and tell the admins after 48 hours.'

    def handle(self, *args, **options):
        self.stdout.write(f'Queued {remind_missing()} feedback digests')
        self.stdout.write(f'Told the admins about {alert_admins()} interviews without feedback for 48 hours')

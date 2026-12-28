from django.core.management.base import BaseCommand
from apps.recruitment.services.interviews import remind_missing


class Command(BaseCommand):
    help = 'Queue one missing-feedback digest per interviewer per Kolkata working day.'

    def handle(self, *args, **options):
        self.stdout.write(f'Queued {remind_missing()} feedback digests')

from django.core.management.base import BaseCommand

from apps.recruitment.services.retention import remind_review


class Command(BaseCommand):
    help = 'Tell HR once a month when candidates are past their review date.'

    def handle(self, *args, **options):
        self.stdout.write(f'Reminded {remind_review()} people.')

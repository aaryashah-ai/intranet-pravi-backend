from django.core.management.base import BaseCommand

from apps.onboarding.services.upkeep import count_joined, remind, remind_documents


class Command(BaseCommand):
    help = 'Remind of open onboarding forms and of documents still owed, and record who has joined; schedule daily.'

    def handle(self, *args, **options):
        self.stdout.write(f'Reminded {remind()} new joiners.')
        self.stdout.write(f'Asked {remind_documents()} people for documents.')
        self.stdout.write(f'Recorded {count_joined()} as joined.')

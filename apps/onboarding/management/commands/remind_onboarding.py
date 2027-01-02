from django.core.management.base import BaseCommand

from apps.onboarding.services.upkeep import count_joined, remind


class Command(BaseCommand):
    help = 'Remind new joiners of an open onboarding form, and record who has joined; schedule daily.'

    def handle(self, *args, **options):
        self.stdout.write(f'Reminded {remind()} new joiners.')
        self.stdout.write(f'Recorded {count_joined()} as joined.')

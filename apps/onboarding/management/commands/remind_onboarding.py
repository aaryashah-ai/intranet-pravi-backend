from django.core.management.base import BaseCommand

from apps.onboarding.services.upkeep import remind


class Command(BaseCommand):
    help = 'Remind new joiners of an onboarding form that is still open; schedule daily.'

    def handle(self, *args, **options):
        self.stdout.write(f'Reminded {remind()} new joiners.')

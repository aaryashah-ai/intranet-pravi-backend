from django.core.management.base import BaseCommand

from apps.onboarding.services.upkeep import clean_up


class Command(BaseCommand):
    help = 'Delete documents that are not needed any more; schedule daily.'

    def handle(self, *args, **options):
        people, deleted = clean_up()
        self.stdout.write(f'Cleared {people} people who did not join; deleted {deleted} files.')

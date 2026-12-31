from django.core.management.base import BaseCommand

from apps.onboarding.services.accounts import close_due, create_due


class Command(BaseCommand):
    help = 'Make the company accounts of new joiners, and close those of people who did not join; schedule every minute.'

    def handle(self, *args, **options):
        done, helped = create_due()
        self.stdout.write(f'Created the accounts of {done} people; {helped} need help; closed {close_due()}.')

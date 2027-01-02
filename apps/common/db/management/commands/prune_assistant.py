from django.core.management.base import BaseCommand

from apps.assistant.queries.conversations import prune


class Command(BaseCommand):
    help = 'Delete conversations with the assistant after 30 days, unfinished drafts after one, and its log after a year; schedule daily.'

    def handle(self, *args, **options):
        conversations, drafts = prune()
        self.stdout.write(f'Deleted {conversations} conversations and {drafts} drafts.')

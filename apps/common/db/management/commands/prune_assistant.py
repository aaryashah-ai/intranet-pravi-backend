from django.core.management.base import BaseCommand

from apps.assistant.queries.conversations import prune


class Command(BaseCommand):
    help = 'Delete conversations with the assistant after 30 days, saved summaries after 90, unfinished drafts after one, and its log after a year; schedule daily.'

    def handle(self, *args, **options):
        conversations, drafts, summaries = prune()
        self.stdout.write(f'Deleted {conversations} conversations, {drafts} drafts and {summaries} summaries.')

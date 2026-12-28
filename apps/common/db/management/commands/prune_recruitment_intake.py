from django.core.management.base import BaseCommand
from django.db import transaction
from apps.recruitment.queries.protection import prune_expired


class Command(BaseCommand):
    help = 'Delete expired bot-token hashes and rate buckets only; schedule hourly.'

    @transaction.atomic
    def handle(self, *args, **options):
        tokens, buckets = prune_expired()
        self.stdout.write(f'Pruned {tokens} expired token hashes and {buckets} old rate buckets.')

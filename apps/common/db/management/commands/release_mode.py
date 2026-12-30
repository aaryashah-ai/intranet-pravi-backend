from django.core.management.base import BaseCommand
from django.db import connection

from apps.common.db.release import reasons_to_pause


class Command(BaseCommand):
    help = 'Prints "live" when the running version can stay online during the waiting migrations, or "pause" and why not.'

    def handle(self, *args, **options):
        reasons = reasons_to_pause(connection)
        self.stdout.write('pause' if reasons else 'live')
        for reason in reasons:
            self.stdout.write(reason)

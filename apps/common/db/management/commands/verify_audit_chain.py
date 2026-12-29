import hmac
import json

from django.core.management.base import BaseCommand, CommandError

from apps.common.db.queries import fetch_all
from apps.common.security.keys import key_ring
from apps.common.services.audit import CHAIN_STARTED, FIELDS, event_hash, unchained_digest


class Command(BaseCommand):
    help = 'Check that no audit event was edited, removed or reordered; schedule daily.'

    def add_arguments(self, parser):
        parser.add_argument('--expect', metavar='SEQUENCE:HASH',
                            help='A head printed earlier and kept outside this database. Detects deleted newest events.')

    def handle(self, *args, **options):
        expected_seq, expected_hash = self.expected(options['expect'])
        keys, seq, previous, started = key_ring('AUDIT_HMAC_KEYS'), 0, '', None
        while rows := fetch_all(f"""SELECT {FIELDS}, chain_seq, prev_hash, event_hash, hash_key_version
                FROM audit_events WHERE chain_seq > %s ORDER BY chain_seq LIMIT 1000""", (seq,)):
            for row in rows:
                seq += 1
                if row['chain_seq'] != seq:
                    raise CommandError(f'Audit event {seq} is missing')
                key = keys.get(row['hash_key_version'])
                if key is None:
                    raise CommandError(f"Audit event {seq} needs key {row['hash_key_version']}, which is not configured")
                current = event_hash(row, seq=seq, prev_hash=previous, key=key)
                if row['prev_hash'] != previous or not hmac.compare_digest(current, row['event_hash']):
                    raise CommandError(f"Audit event {seq} ({row['id']}) was changed")
                if seq == expected_seq and not hmac.compare_digest(current, expected_hash):
                    raise CommandError(f'Audit event {seq} differs from the saved head')
                if seq == 1 and row['action'] == CHAIN_STARTED:
                    started = row['new_value']
                previous = current
        if seq < expected_seq:
            raise CommandError(f'Events after {seq} are missing; the saved head is {expected_seq}')
        self.check_earlier(json.loads(started) if isinstance(started, str) else started, seq)
        self.stdout.write(self.style.SUCCESS(f'{seq} chained audit events verified.'))
        self.stdout.write(f'Store this head outside the database: {seq}:{previous}')

    def expected(self, value):
        if not value:
            return 0, ''
        seq, _, digest = value.partition(':')
        if not seq.isdigit() or int(seq) < 1 or len(digest) != 64 or not digest.isascii():
            raise CommandError('--expect must look like SEQUENCE:HASH')
        return int(seq), digest

    def check_earlier(self, started, seq):
        count, digest = unchained_digest()
        if started is None and seq == 0:
            return  # Chaining begins with the next audit event.
        recorded = (started['earlier_events'], started['earlier_sha256']) if started else (0, None)
        if count != recorded[0] or (count and digest != recorded[1]):
            raise CommandError('Events from before chaining were changed, or events were added outside the chain')

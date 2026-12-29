from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.recruitment.queries import retention
from apps.recruitment.services.retention import anonymize_candidate


class Command(BaseCommand):
    help = 'Remove personal details of candidates past their review date. Lists them only, unless --apply is given.'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Permanently remove the details.')
        parser.add_argument('--limit', type=int, default=100)

    def handle(self, *args, **options):
        if not 1 <= options['limit'] <= 1000:
            raise CommandError('Limit must be between 1 and 1000')
        if options['apply'] and not settings.CANDIDATE_ANONYMIZATION_APPROVED:
            raise CommandError('Set CANDIDATE_ANONYMIZATION_APPROVED=true only after HR and legal approve this policy')
        candidates = retention.eligible_candidates(options['limit'])
        if not options['apply']:
            for candidate_id in candidates:
                self.stdout.write(str(candidate_id))
            self.stdout.write(f'Dry run: {len(candidates)} candidates are eligible. Nothing was changed.')
            return
        done = sum(anonymize_candidate(candidate_id) for candidate_id in candidates)
        self.stdout.write(f'Anonymized {done} candidates.')

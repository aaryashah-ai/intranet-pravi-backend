from uuid import uuid4

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.common.services.delivery import send_email, senders
from apps.recruitment.integrations.http import ProviderError


class Command(BaseCommand):
    help = 'Send one test email now, to check the mail settings.'

    def add_arguments(self, parser):
        parser.add_argument('--to', help='Recipient. Not needed when EMAIL_REDIRECT_TO is set.')

    def handle(self, *args, **options):
        if 'email' not in senders():
            raise CommandError('Set SMTP_HOST and EMAIL_FROM first')
        if not (options['to'] or settings.EMAIL_REDIRECT_TO):
            raise CommandError('Choose a recipient with --to')
        try:
            send_email({'id': uuid4(), 'to_email': options['to'] or 'test', 'cc_emails': [], 'data': {'kind': 'test'},
                        'subject': 'Pravi Intranet test email', 'body': 'Email from the intranet works.'})
        except ProviderError as exc:
            # Only the kind of error and its number: the server's answer can contain addresses.
            cause = exc.__cause__
            raise CommandError(f"{exc.code}: {type(cause).__name__} {getattr(cause, 'smtp_code', '')}".strip()) from exc
        self.stdout.write('The mail server accepted the test email.')

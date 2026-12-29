"""One-time operator setup: let the dedicated organizer account's calendar be managed by this backend."""
import base64
import hashlib
import secrets
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from google.auth import exceptions as google_exceptions
from google.oauth2 import id_token

from apps.accounts.google import BoundedRequest
from apps.recruitment.integrations.google_calendar import PROVIDER, TOKEN_URL
from apps.recruitment.integrations.http import body, call, ProviderError

SCOPE = 'openid email https://www.googleapis.com/auth/calendar.events'


def receive_code(server, state, timeout=300):
    """Wait on the loopback address for Google's redirect carrying our own state value."""
    result = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            query = {key: values[0] for key, values in parse_qs(urlsplit(self.path).query).items()}
            matched = secrets.compare_digest(query.get('state', '').encode(), state.encode())
            if matched:
                result.update(query)
            self.send_response(200 if matched else 400)
            self.send_header('Content-Type', 'text/plain')
            self.end_headers()
            self.wfile.write(b'You can close this tab and return to the terminal.' if matched else b'Unexpected request.')

        def log_message(self, *args):
            pass  # Request lines contain the authorization code.

    server.RequestHandlerClass = Handler
    server.timeout = 1
    deadline = time.monotonic() + timeout
    while not result and time.monotonic() < deadline:
        server.handle_request()
    if not result.get('code'):
        raise CommandError('Google authorization was cancelled or timed out')
    return result['code']


class Command(BaseCommand):
    help = 'Sign in once as the interview organizer account and print its GOOGLE_CALENDAR_REFRESH_TOKEN.'

    def handle(self, *args, **options):
        organizer = settings.GOOGLE_CALENDAR_ORGANIZER_EMAIL
        if not (settings.GOOGLE_CALENDAR_CLIENT_ID and settings.GOOGLE_CALENDAR_CLIENT_SECRET and organizer):
            raise CommandError('Set GOOGLE_CALENDAR_CLIENT_ID, GOOGLE_CALENDAR_CLIENT_SECRET and GOOGLE_CALENDAR_ORGANIZER_EMAIL')
        state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
        with HTTPServer(('127.0.0.1', 0), BaseHTTPRequestHandler) as server:
            redirect_uri = f'http://127.0.0.1:{server.server_port}'
            self.stdout.write(f'Open this address and sign in as {organizer}:\n')
            self.stdout.write('https://accounts.google.com/o/oauth2/v2/auth?' + urlencode({
                'client_id': settings.GOOGLE_CALENDAR_CLIENT_ID, 'redirect_uri': redirect_uri, 'response_type': 'code',
                'scope': SCOPE, 'state': state, 'code_challenge': challenge, 'code_challenge_method': 'S256',
                'access_type': 'offline', 'prompt': 'consent', 'login_hint': organizer}))
            code = receive_code(server, state)
        try:
            tokens = body(PROVIDER, call(PROVIDER, 'POST', TOKEN_URL, data={
                'grant_type': 'authorization_code', 'code': code, 'redirect_uri': redirect_uri, 'code_verifier': verifier,
                'client_id': settings.GOOGLE_CALENDAR_CLIENT_ID, 'client_secret': settings.GOOGLE_CALENDAR_CLIENT_SECRET}))
            claims = id_token.verify_oauth2_token(tokens.get('id_token'), BoundedRequest(),
                                                  audience=settings.GOOGLE_CALENDAR_CLIENT_ID)
        except (ProviderError, ValueError, TypeError, google_exceptions.GoogleAuthError) as exc:
            raise CommandError('Google did not complete the authorization; check the client settings') from exc
        if claims.get('email', '').lower() != organizer:
            raise CommandError(f'Signed in with a different account; use {organizer}')
        if 'https://www.googleapis.com/auth/calendar.events' not in tokens.get('scope', '').split() or not tokens.get('refresh_token'):
            raise CommandError('Calendar access was not granted; run this again and allow it')
        self.stdout.write('\nStore this secret in backend .env or deployment secrets, never in Git:')
        self.stdout.write('GOOGLE_CALENDAR_REFRESH_TOKEN=' + tokens['refresh_token'])

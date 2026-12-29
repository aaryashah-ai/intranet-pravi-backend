"""Zoom meetings on the company's licensed host account (Server-to-Server OAuth app)."""
from datetime import timedelta, timezone
from functools import cached_property
from math import ceil
from urllib.parse import quote

from django.conf import settings

from .http import access_token, body, call, ProviderError

PROVIDER = 'zoom'
API = 'https://api.zoom.us/v2'


def configured():
    return bool(settings.ZOOM_ACCOUNT_ID and settings.ZOOM_CLIENT_ID and settings.ZOOM_CLIENT_SECRET
                and settings.ZOOM_HOST_EMAIL)


def reference(interview):
    return f"Pravi interview {interview['id']}"


class Zoom:
    @cached_property
    def headers(self):
        token = access_token(PROVIDER, 'https://zoom.us/oauth/token',
                             params={'grant_type': 'account_credentials', 'account_id': settings.ZOOM_ACCOUNT_ID},
                             auth=(settings.ZOOM_CLIENT_ID, settings.ZOOM_CLIENT_SECRET))
        return {'Authorization': f'Bearer {token}'}

    def send(self, method, path, **kwargs):
        if not configured():
            raise ProviderError('zoom_not_configured', retryable=False)
        return call(PROVIDER, method, API + path, headers=self.headers, **kwargs)

    @property
    def host_path(self):
        return f"/users/{quote(settings.ZOOM_HOST_EMAIL, safe='')}/meetings"

    def find(self, interview):
        """Zoom has no idempotency key, so look for a meeting left by an interrupted attempt."""
        page = ''
        while True:
            data = body(PROVIDER, self.send('GET', self.host_path, params={
                'type': 'scheduled', 'page_size': 300, 'next_page_token': page}))
            for meeting in data.get('meetings', []):
                if meeting.get('agenda') == reference(interview):
                    return meeting
            page = data.get('next_page_token')
            if not page:
                return None

    def save(self, interview, *, title):
        """Create or move the meeting; return its ID and join link."""
        values = {
            'topic': title[:200], 'type': 2, 'agenda': reference(interview), 'timezone': 'Asia/Kolkata',
            'start_time': interview['starts_at'].astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
            'duration': ceil((interview['ends_at'] - interview['starts_at']) / timedelta(minutes=1)),
            # Nobody signs in as the shared host, so guests must be able to start. The link carries the passcode.
            'settings': {'join_before_host': True, 'jbh_time': 0, 'waiting_room': False},
        }
        meeting_id, link = interview['zoom_meeting_id'], interview['meeting_link']
        if not meeting_id or not link:
            found = self.find(interview)
            if found:
                meeting_id, link = str(found['id']), found['join_url']
        if meeting_id and link:
            if self.send('PATCH', f'/meetings/{meeting_id}', json=values, allow=(404,)).status_code != 404:
                return meeting_id, link
        # First attempt, or somebody deleted the meeting inside Zoom.
        created = body(PROVIDER, self.send('POST', self.host_path, json=values))
        if not created.get('id') or not created.get('join_url'):
            raise ProviderError('zoom_invalid_response')
        return str(created['id']), created['join_url']

    def cancel(self, interview):
        meeting_id = interview['zoom_meeting_id']
        if not meeting_id:
            found = self.find(interview) if configured() else None
            meeting_id = found and found['id']
        if meeting_id:
            self.send('DELETE', f'/meetings/{meeting_id}', allow=(404,))

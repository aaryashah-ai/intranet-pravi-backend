"""One calendar event per interview, owned by the company's dedicated organizer account."""
from functools import cached_property
from urllib.parse import quote
from uuid import uuid4

from django.conf import settings

from .http import access_token, body, call, ProviderError

PROVIDER = 'google_calendar'
TOKEN_URL = 'https://oauth2.googleapis.com/token'


def configured():
    return bool(settings.GOOGLE_CALENDAR_CLIENT_ID and settings.GOOGLE_CALENDAR_CLIENT_SECRET
                and settings.GOOGLE_CALENDAR_REFRESH_TOKEN)


def event_id(interview):
    # Derived from our ID (hex is valid base32hex), so a repeated create cannot book a second event.
    return interview['calendar_event_id'] or interview['id'].hex


def meet_request():
    return {'createRequest': {'requestId': uuid4().hex, 'conferenceSolutionKey': {'type': 'hangoutsMeet'}}}


def meet_link(event):
    return event.get('hangoutLink') or next(
        (entry.get('uri') for entry in event.get('conferenceData', {}).get('entryPoints', [])
         if entry.get('entryPointType') == 'video'), None)


class GoogleCalendar:
    def __init__(self):
        self.events = f"https://www.googleapis.com/calendar/v3/calendars/{quote(settings.GOOGLE_CALENDAR_ID, safe='')}/events"

    @cached_property
    def headers(self):
        token = access_token(PROVIDER, TOKEN_URL, data={
            'grant_type': 'refresh_token', 'refresh_token': settings.GOOGLE_CALENDAR_REFRESH_TOKEN,
            'client_id': settings.GOOGLE_CALENDAR_CLIENT_ID, 'client_secret': settings.GOOGLE_CALENDAR_CLIENT_SECRET,
        })
        return {'Authorization': f'Bearer {token}'}

    def send(self, method, path='', **kwargs):
        return call(PROVIDER, method, self.events + path, headers=self.headers, **kwargs)

    def get(self, key):
        response = self.send('GET', '/' + key, allow=(404, 410))
        return None if response.status_code in (404, 410) else body(PROVIDER, response)

    def save(self, interview, *, title, description, attendees, location=None):
        """Create or update the single event; return its ID and Meet link (None while Google prepares it)."""
        key, meet = event_id(interview), interview['provider'] == 'google_meet'
        revision = str(interview['revision'])
        values = {
            'summary': title, 'description': description, 'status': 'confirmed', 'visibility': 'private',
            'start': {'dateTime': interview['starts_at'].isoformat(), 'timeZone': 'Asia/Kolkata'},
            'end': {'dateTime': interview['ends_at'].isoformat(), 'timeZone': 'Asia/Kolkata'},
            'attendees': [{'email': email} for email in attendees],
            # The candidate must not receive staff addresses, or staff the candidate's private address.
            'guestsCanSeeOtherGuests': False, 'guestsCanInviteOthers': False, 'guestsCanModify': False,
            # Visible to the organizer account only; tells a retry that guests were already notified.
            'extendedProperties': {'private': {'interview_revision': revision}},
        }
        if location:
            values['location'] = location
        # Our own email tells everybody. Google writes only to guests without Google Calendar, who get the event from that email.
        params = {'sendUpdates': 'externalOnly', 'conferenceDataVersion': 1}
        event = self.get(key) if interview['calendar_event_id'] else None
        if event is None:
            create = {**values, 'id': key, **({'conferenceData': meet_request()} if meet else {})}
            response = self.send('POST', params=params, json=create, allow=(409,))
            event = self.get(key) if response.status_code == 409 else body(PROVIDER, response)
            if event is None:
                raise ProviderError('google_calendar_event_missing')
        conference = event.get('conferenceData', {}).get('createRequest', {}).get('status', {}).get('statusCode')
        needs_meet = meet and not meet_link(event) and conference != 'pending'
        saved = event.get('extendedProperties', {}).get('private', {}).get('interview_revision')
        if (saved != revision or event.get('status') == 'cancelled' or needs_meet
                or (location and event.get('location') != location)):
            event = body(PROVIDER, self.send('PATCH', '/' + key, params=params, json={
                **values, **({'conferenceData': meet_request()} if needs_meet else {})}))
        return key, meet_link(event) if meet else None

    def cancel(self, interview, *, notify):
        # Attempted even without a saved ID: a worker may have stopped just after creating the event.
        self.send('DELETE', '/' + event_id(interview), allow=(404, 410),
                  params={'sendUpdates': 'externalOnly' if notify else 'none'})

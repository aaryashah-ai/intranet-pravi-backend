"""Deliver saved interviews to Google Calendar, Meet and Zoom.

The database holds the desired state. Each run claims one interview, calls the providers outside any
transaction, then records the result only if nobody changed the interview meanwhile.
"""
import logging

from django.conf import settings
from django.utils import timezone
from ninja.errors import HttpError

from apps.common import permissions as P
from apps.common.authorization import require_permission
from apps.common.services.actors import current_actor
from apps.common.services.audit import audited_transaction
from apps.common.services.messaging import staff_alert
from apps.people.services.common import write_transaction
from apps.recruitment.integrations import google_calendar, zoom
from apps.recruitment.integrations.http import ProviderError
from apps.recruitment.queries import automatic_emails, interview_sync as q, interviews
from apps.recruitment.services import interview_emails
from apps.recruitment.services.interviews import detail, scoped
from apps.recruitment.services.workflow import audit

logger = logging.getLogger(__name__)
# Waits of 1, 2, 4, 8 and 16 minutes: HR hears about a lasting failure in about half an hour.
MAX_ATTEMPTS = 6


def deliver(interview, calendar, meetings):
    if interview['status'] == 'cancelled':
        upcoming = interview['ends_at'] > timezone.now()
        calendar.cancel(interview, notify=upcoming)
        if interview['provider'] == 'zoom' and upcoming:
            meetings.cancel(interview)
        return
    invitation = q.invitation(interview['application_id'])
    title = f"Interview: {invitation['job_title']} - {interview['round_name']}"
    people = [*interviews.panel(interview['id']), *automatic_emails.hr(interview['id']), invitation]
    # The same person can be both HR and interviewer; a deactivated scheduler is absent.
    attendees = list(dict.fromkeys(person['email'].lower() for person in people if person and person['email']))
    if settings.EMAIL_REDIRECT_TO:  # Like email, invitations from staging reach only the testers.
        attendees = [address.lower() for address in settings.EMAIL_REDIRECT_TO]
    link = None
    if interview['provider'] == 'zoom':
        meeting_id, link = meetings.save(interview, title=title)
        # Saved before the calendar call, so a calendar failure cannot lose the meeting.
        q.save_zoom(interview['id'], meeting_id, link)
    # Every guest, including the candidate, reads this text. Keep notes, pay and feedback out.
    description = {'google_meet': 'Join using the Google Meet link in this event.', 'zoom': f'Join on Zoom: {link}',
                   'in_person': 'This interview is in person. HR will confirm the venue.'}[interview['provider']]
    event_id, meet_link = calendar.save(interview, title=title, description=description, attendees=attendees, location=link)
    q.save_event(interview['id'], event_id, meet_link)
    if interview['provider'] == 'google_meet' and not meet_link:
        raise ProviderError('google_meet_link_pending')


@audited_transaction
def record_success(interview):
    if q.complete(interview):
        audit(None, 'interviews.calendar_synced', interview['application_id'],
              interview_id=interview['id'], revision=interview['revision'])
        # The link was saved while the event was booked, after this copy of the interview was read.
        interview_emails.tell(interviews.get(interview['id']))
    q.release(interview)


@audited_transaction
def record_failure(interview, error):
    final = not error.retryable or interview['sync_attempts'] >= MAX_ATTEMPTS
    if q.fail(interview, error.code, final, 2 ** (interview['sync_attempts'] - 1)) and final:
        audit(None, 'interviews.calendar_failed', interview['application_id'],
              interview_id=interview['id'], revision=interview['revision'], error=error.code)
        scheduler = interviews.scheduler(interview['scheduled_by'])
        if scheduler:
            staff_alert(key=f"interview:{interview['id']}:{interview['revision']}:sync_failed:{timezone.now().isoformat()}",
                        recipient=scheduler, application_id=interview['application_id'],
                        title='The calendar invitation could not be sent',
                        round=interview['round'], when=interview['starts_at'])
    q.release(interview)


def sync_pending(limit=50):
    calendar, meetings = google_calendar.GoogleCalendar(), zoom.Zoom()
    synced = failed = 0
    for _ in range(limit):
        interview = q.claim()
        if interview is None:
            break
        try:
            deliver(interview, calendar, meetings)
        except Exception as exc:  # One faulty interview must not stop everyone else's invitations.
            if not isinstance(exc, ProviderError):
                logger.error('Interview sync error %s for %s', type(exc).__name__, interview['id'])
                exc = ProviderError('unexpected_error')
            record_failure(interview, exc)
            failed += 1
        else:
            record_success(interview)
            synced += 1
    return synced, failed


@write_transaction
def retry(actor, interview_id):
    actor = current_actor(actor)
    require_permission(actor, P.INTERVIEWS_UPDATE)
    interview = scoped(actor, interview_id)
    if interview['integration_status'] != 'failed':
        raise HttpError(409, 'Only a failed calendar booking can be retried')
    q.retry(interview_id)
    audit(actor.id, 'interviews.calendar_retried', interview['application_id'], interview_id=interview_id)
    return detail(actor, interview_id)

"""Tell the candidate, the interviewers and HR about an interview, once its calendar event is right."""
import json
from datetime import datetime

from django.utils import timezone
from ninja.errors import HttpError

from apps.common import permissions as P
from apps.common.authorization import require_permission
from apps.common.queries.messaging import enqueue
from apps.common.services.actors import current_actor
from apps.common.services.messaging import staff_alert, web_address
from apps.people.services.common import found, write_transaction
from apps.recruitment.queries import automatic_emails as queries, interviews
from apps.recruitment.services.automatic_emails import clock, compose, day, meeting_block
from apps.recruitment.services.workflow import audit

CANDIDATE = 'candidate'


def decoded(value):
    return json.loads(value) if isinstance(value, str) else value


def names(people):
    return ' and '.join(person['name'] for person in people)


def guests(interview, person):
    """Everybody at the interview, once: an interviewer who is also HR gets the interviewer's email."""
    result = {CANDIDATE: {'reader': 'candidate', 'email': person['email'], 'name': person['full_name'], 'user_id': None}} if person['email'] else {}
    for reader, members in (('interviewer', interviews.panel(interview['id'])), ('hr', queries.hr(interview['id']))):
        for member in members:
            result.setdefault(str(member['user_id']), {**member, 'reader': reader})
    return result


def values(interview, person, hr):
    panel = interviews.panel(interview['id'])
    return {
        'candidate_name': person['full_name'], 'job_title': person['job_title'], 'round_name': interview['round_name'],
        'date': day(interview['starts_at']), 'start_time': clock(interview['starts_at']), 'end_time': clock(interview['ends_at']),
        'meeting_link': interview['meeting_link'], 'meeting_details': meeting_block(interview['provider'], interview['meeting_link']),
        'interviewer_names': names(panel), 'hr_name': hr[0]['name'] if hr else 'HR Team',
        'reason': queries.reason(interview['id'], interview['revision']),
        'portal_link': web_address(f"/recruitment/applications/{interview['application_id']}"),
    }


def tell(interview):
    """Queue the emails for this version of the interview. Call it in the transaction that records the calendar success."""
    saved = queries.told(interview['id'])
    # Whom we told as what, and the time each of them knows.
    readers = decoded(saved['told'])
    before = dict.fromkeys(readers, (saved['told_starts_at'], saved['told_ends_at']))
    for waiting in queries.drop_waiting(interview['id'], interview['revision']):
        key = str(waiting['recipient_id'] or CANDIDATE)
        if waiting['mail_kind'] == 'scheduled':
            before.pop(key, None)  # They never heard of it, so they still read "scheduled".
        elif key in before:
            before[key] = tuple(datetime.fromisoformat(moment) for moment in decoded(waiting['data'])['old'])
    person = queries.booking(interview['id'])
    current = {} if interview['status'] == 'cancelled' else guests(interview, person)
    if interview['ends_at'] > timezone.now():
        hr = queries.hr(interview['id'])
        shared = values(interview, person, hr)
        reply_to = hr[0]['email'] if hr else None
        for key, guest in current.items():
            if key not in before:
                queue(interview, 'scheduled', guest, shared, reply_to)
            elif before[key] != (interview['starts_at'], interview['ends_at']):
                old = before[key]
                queue(interview, 'rescheduled', guest, shared | {'old_date': day(old[0]), 'old_start_time': clock(old[0])}, reply_to, old)
        for guest in leaving(interview, person, {key: readers[key] for key in before.keys() - current.keys()}):
            queue(interview, 'cancelled', guest, shared, reply_to)
    queries.remember(interview['id'], json.dumps({key: guest['reader'] for key, guest in current.items()}), interview['starts_at'], interview['ends_at'])


def leaving(interview, person, readers):
    """Everybody who was told and is not at the interview any more."""
    cancelled = interview['status'] == 'cancelled'
    if CANDIDATE in readers and person['email']:
        yield {'reader': 'candidate', 'email': person['email'], 'name': person['full_name'], 'user_id': None}
    for member in queries.people(key for key in readers if key != CANDIDATE):
        reader = readers[str(member['user_id'])]
        if cancelled or reader == 'interviewer':  # A job that got another HR owner still has its interview.
            yield {**member, 'reader': reader,
                   'notice': 'This interview has been cancelled.' if cancelled else 'Somebody else takes this interview now.'}


def queue(interview, kind, guest, shared, reply_to, old=None):
    email = compose(f"{kind}_{guest['reader']}", shared | {'recipient_name': guest['name'], 'notice': guest.get('notice')})
    if email is None:
        return
    key = guest['user_id'] or CANDIDATE
    enqueue(dedupe_key=f"interview:{interview['id']}:{interview['revision']}:{key}:mail", application_id=interview['application_id'],
            created_by=None, channel='email', to_email=guest['email'], **email,
            reply_to=reply_to if guest['reader'] == 'candidate' else None,
            # A cancellation still helps until the interview would have ended.
            expires_at=interview['ends_at'] if kind == 'cancelled' else interview['starts_at'],
            interview_id=interview['id'], interview_revision=interview['revision'], recipient_id=guest['user_id'], mail_kind=kind,
            data={'kind': 'interview', **({'old': [moment.isoformat() for moment in old]} if old else {})})


def alert_failure(message):
    """HR hears in the portal that somebody could not be reached. Sending an email about email would not help."""
    for person in queries.hr(message['interview_id']):
        staff_alert(key=f"mail_failed:{message['id']}:{message['attempts']}:{person['user_id']}", recipient=person,
                    application_id=message['application_id'], title='An interview email could not be delivered', email=False)


@write_transaction
def send_again(actor, interview_id, message_id):
    actor = current_actor(actor)
    require_permission(actor, P.INTERVIEWS_UPDATE)
    interview = found(interviews.get(interview_id), 'Interview')
    message = found(next((row for row in queries.history(interview_id) if row['id'] == message_id), None), 'Email')
    if not message['can_resend']:
        raise HttpError(409, 'Only a failed email about the latest change can be sent again')
    # The address may have been corrected since.
    if message['recipient_id']:
        address = next((row['email'] for row in queries.people([message['recipient_id']])), None)
    else:
        address = queries.booking(interview_id)['email']
    if not address:
        raise HttpError(409, 'This person has no address any more')
    queries.queue_again(message_id, address)
    audit(actor.id, 'interviews.email_sent_again', interview['application_id'], interview_id=interview_id, message_id=message_id)
    return queries.history(interview_id)

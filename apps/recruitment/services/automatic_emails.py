"""The emails the system sends by itself: their readers, placeholders, built-in design and the version an admin wrote."""
from datetime import timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone
from django.utils.html import format_html, format_html_join
from django.utils.safestring import mark_safe
from ninja.errors import HttpError

from apps.common import permissions as P
from apps.common.authorization import require_permission
from apps.common.queries.messaging import enqueue
from apps.common.services.actors import current_actor
from apps.common.services.audit import record_event
from apps.common.services.email_html import button, paragraphs, render, RULE, INK, SOFT, SANS
from apps.common.services.messaging import web_address
from apps.onboarding.configuration import is_on
from apps.people.services.common import found, write_transaction
from apps.recruitment.queries import automatic_emails as queries
from apps.recruitment.services.email_design import check, fill

LOCAL = ZoneInfo('Asia/Kolkata')
JOIN = {'google_meet': 'Join with Google Meet', 'zoom': 'Join on Zoom'}

LABELS = {
    'recipient_name': "Reader's name", 'candidate_name': "Candidate's name", 'job_title': 'Job title', 'round_name': 'Interview round',
    'date': 'Date', 'start_time': 'Start time', 'end_time': 'End time', 'old_date': 'Date before', 'old_start_time': 'Time before',
    'meeting_details': 'Join button', 'meeting_link': 'Meeting address', 'interviewer_names': 'Interviewers', 'hr_name': 'HR person', 'hours': 'Hours since the interview', 'document_list': 'Documents still missing',
    'reason': 'Reason for the change', 'notice': 'What happened', 'portal_link': 'Address in the intranet',
    'joining_date': 'Joining date', 'due_date': 'Forms needed by', 'company_email': 'Company email', 'password_step': 'How they get the password',
    'sign_in_link': 'Address of the sign-in page',
    'feedback_list': 'List of pending forms', 'pending_count': 'Number of pending forms',
}
# Whole pieces of HTML, so they cannot stand in a subject.
BLOCKS = {'meeting_details', 'feedback_list', 'document_list'}
ABOUT = {'recipient_name', 'candidate_name', 'job_title', 'round_name', 'date', 'start_time', 'end_time', 'interviewer_names', 'hr_name'}
MEETING = {'meeting_details', 'meeting_link'}
BEFORE = {'old_date', 'old_start_time'}
# Never for candidates: reasons are written for colleagues, and candidates have no account.
STAFF = {'portal_link'}
# A new joiner has an account from the first email on.
JOINER = {'recipient_name', 'job_title', 'joining_date', 'due_date', 'company_email', 'hr_name', 'portal_link'}
SIGN_IN = 'onboarding_form'

WHEN = (('Date', '{{date}}'), ('Time', '{{start_time}} to {{end_time}} IST'))
WAS = (('Before', '{{old_date}}, {{old_start_time}} IST'),)
WHO = (('Candidate', '{{candidate_name}}'), ('Job', '{{job_title}}'), ('Round', '{{round_name}}'))
SIGNED = 'Regards,\nHR Team\nPravi Research'


def design(title, body, details=(), block='', closing='', footer='Pravi Research · Sent by the Pravi Intranet'):
    return str(render(title=title, body=body, details=details, after=mark_safe(block + paragraphs(closing) if closing else block), footer=footer))


def letter(title, body, details, block, closing):
    return design(title, 'Dear {{recipient_name}},\n\n' + body, details, block, closing + '\n\n' + SIGNED, 'Pravi Research')


def portal(label='Open in the intranet'):
    return button('{{portal_link}}', label)


ROUND = (('Job', '{{job_title}}'), ('Round', '{{round_name}}'))
# Key: (name, reader, placeholders, subject, HTML)
# What an email about missing feedback can say.
OVERDUE = {'recipient_name', 'pending_count', 'hours', 'feedback_list', 'portal_link'}
EMAILS = {
    'scheduled_candidate': ('Interview Scheduled', 'candidate', ABOUT | MEETING, 'Your interview for {{job_title}} on {{date}}',
        letter('Your interview is scheduled', 'Thank you for your interest in Pravi Research. We would like to invite you to an interview.',
               ROUND + WHEN, '{{meeting_details}}', 'Please join a few minutes early. If the time does not suit you, reply to this email.')),
    'scheduled_interviewer': ('Interview Scheduled', 'interviewer', ABOUT | MEETING | STAFF,
        'Interview with {{candidate_name}} on {{date}}, {{start_time}}',
        design('You have an interview', 'Hi {{recipient_name}},\n\nYou are interviewing {{candidate_name}}. It is in your Google Calendar.',
               WHO + WHEN, '{{meeting_details}}' + portal('See the candidate'))),
    'scheduled_hr': ('Interview Scheduled', 'hr', ABOUT | MEETING | STAFF, 'Interview booked: {{candidate_name}}, {{date}}',
        design('Interview booked', 'Hi {{recipient_name}},\n\nThe candidate and the interviewers have been told.',
               WHO + (('Interviewers', '{{interviewer_names}}'),) + WHEN, '{{meeting_details}}' + portal())),
    'rescheduled_candidate': ('Interview Rescheduled', 'candidate', ABOUT | MEETING | BEFORE, 'New time for your interview: {{date}}, {{start_time}}',
        letter('Your interview has a new time', 'Your interview with Pravi Research has moved. Please use the details below.',
               ROUND + WHEN + WAS, '{{meeting_details}}', 'We are sorry for the change. If the new time does not suit you, reply to this email.')),
    'rescheduled_interviewer': ('Interview Rescheduled', 'interviewer', ABOUT | MEETING | BEFORE | STAFF | {'reason'},
        'New time: interview with {{candidate_name}}, {{date}}, {{start_time}}',
        design('An interview has a new time', 'Hi {{recipient_name}},\n\nYour interview with {{candidate_name}} has moved. Your calendar is up to date.',
               WHO + WHEN + WAS + (('Reason', '{{reason}}'),), '{{meeting_details}}' + portal('See the candidate'))),
    'rescheduled_hr': ('Interview Rescheduled', 'hr', ABOUT | MEETING | BEFORE | STAFF | {'reason'}, 'Interview moved: {{candidate_name}}, {{date}}',
        design('Interview moved', 'Hi {{recipient_name}},\n\nThe candidate and the interviewers have been told the new time.',
               WHO + (('Interviewers', '{{interviewer_names}}'),) + WHEN + WAS + (('Reason', '{{reason}}'),), '{{meeting_details}}' + portal())),
    'cancelled_candidate': ('Interview Cancelled', 'candidate', ABOUT, 'Your interview on {{date}} is cancelled',
        letter('Your interview is cancelled', 'We are sorry, but the interview below will not take place.', ROUND + WHEN, '',
               'We will contact you if there is a new time. If you have a question, reply to this email.')),
    'cancelled_interviewer': ('Interview Cancelled', 'interviewer', ABOUT | STAFF | {'reason', 'notice'},
        'No longer needed: interview with {{candidate_name}} on {{date}}',
        design('You no longer have this interview', 'Hi {{recipient_name}},\n\n{{notice}} It has been removed from your calendar.',
               WHO + WHEN + (('Reason', '{{reason}}'),))),
    'cancelled_hr': ('Interview Cancelled', 'hr', ABOUT | STAFF | {'reason'}, 'Interview cancelled: {{candidate_name}}, {{date}}',
        design('Interview cancelled', 'Hi {{recipient_name}},\n\nThe candidate and the interviewers have been told.',
               WHO + WHEN + (('Reason', '{{reason}}'),), portal())),
    'feedback_interviewer': ('Feedback Pending', 'interviewer', {'recipient_name', 'pending_count', 'feedback_list', 'portal_link'},
        'Interview feedback pending: {{pending_count}}',
        design('Your feedback is needed', 'Hi {{recipient_name}},\n\nThese candidates are waiting for your feedback. HR decides once you have given it.',
               (), '{{feedback_list}}')),
    'feedback_overdue_manager': ('Feedback Overdue', 'manager', OVERDUE, 'Interview feedback missing for your job: {{pending_count}}',
        design('Feedback is missing', 'Hi {{recipient_name}},\n\nMore than {{hours}} hours after these interviews for your job, nobody has filled in '
               'the feedback form. Please ask the interviewers for it.', (), '{{feedback_list}}')),
    'feedback_overdue_hr': ('Feedback Overdue', 'hr', OVERDUE, 'Interview feedback missing: {{pending_count}}',
        design('Feedback is missing', 'Hi {{recipient_name}},\n\nMore than {{hours}} hours after these interviews, nobody has filled in the feedback '
               'form. The interviewers get a reminder every working day.', (), '{{feedback_list}}')),
    'feedback_overdue_admin': ('Feedback Overdue', 'admin', OVERDUE, 'Interview feedback overdue for {{hours}} hours: {{pending_count}}',
        design('Feedback is overdue', 'Hi {{recipient_name}},\n\nMore than {{hours}} hours after these interviews, nobody has filled in the feedback form. '
               'The interviewers get a reminder every working day.', (), '{{feedback_list}}')),
    SIGN_IN: ('Onboarding Started', 'joiner', JOINER | {'password_step', 'sign_in_link'}, 'Welcome to Pravi, your company account is ready',
        design('Welcome to Pravi', 'Hello {{recipient_name}},\n\nWe are happy that you are joining us as {{job_title}}. Your company account is ready.\n\n'
               '1. {{password_step}}. Sign in to Google with it and choose your own.\n2. Open the intranet and press Sign in with Google.\n'
               '3. Fill in your personal details and upload your documents. You can stop and go on later.',
               (('Company email', '{{company_email}}'), ('Forms needed by', '{{due_date}}'), ('Joining date', '{{joining_date}}')),
               button('{{sign_in_link}}', 'See how to sign in') + portal('Open the intranet'),
               'The sign-in page is only for you. Please do not forward this email.', 'Pravi Research')),
    'onboarding_again': ('Forms Sent Back', 'joiner', JOINER, 'Please correct your onboarding forms',
        design('A few answers need a correction', 'Hello {{recipient_name}},\n\nThank you for your forms. Sign in to the intranet as {{company_email}} to see '
               'which answers need a correction, and why.', (), portal('Open the forms'), footer='Pravi Research')),
    'onboarding_reminder': ('Forms Still Open', 'joiner', JOINER, 'Your onboarding forms are still open',
        design('Your forms are not complete yet', 'Hello {{recipient_name}},\n\nPlease sign in to the intranet as {{company_email}} and send your forms.',
               (('Needed by', '{{due_date}}'),), portal('Open the forms'), footer='Pravi Research')),
    'onboarding_documents': ('Documents Pending', 'joiner', JOINER | {'document_list'}, 'Your documents are still pending',
        design('Please upload your documents', 'Hello {{recipient_name}},\n\nThese documents are still missing. Please upload them under My Profile. '
               'You will get this reminder every day until they are in.', (), '{{document_list}}' + portal('Upload the documents'), footer='Pravi Research')),
    'onboarding_ready': ('Forms Verified', 'joiner', JOINER, 'Welcome to the Pravi intranet',
        design('The intranet is open for you', 'Hello {{recipient_name}},\n\nThank you, everything is verified. Sign in as {{company_email}}.', (),
               portal('Open the intranet'), footer='Pravi Research')),
}


def day(moment):
    local = moment.astimezone(LOCAL)
    return f'{local:%A}, {local.day} {local:%B %Y}'


def day_only(moment):
    return f'{moment.day} {moment:%B %Y}'


def clock(moment):
    local = moment.astimezone(LOCAL)
    return f'{local.hour % 12 or 12}:{local:%M %p}'


def meeting_block(provider, link):
    if provider == 'in_person' or not link:
        return paragraphs('This interview is in person. HR will confirm the venue.')
    return button(link, JOIN[provider]) + paragraphs(link)


def list_block(items):
    return format_html('<ul style="margin:0 0 20px;padding-left:20px;' + SANS + ';font-size:14px;line-height:22px;color:' + INK + '">{}</ul>',
                       format_html_join('', '<li>{}</li>', ((item,) for item in items)))


def feedback_block(rows, label='Give feedback'):
    """rows are (candidate, job and round, when, full address of the page the button opens)."""
    line = ('<tr><td style="padding:12px 16px 12px 0;border-top:1px solid ' + RULE + ';' + SANS + ';font-size:14px;line-height:20px;color:' + SOFT + '">'
            '<b style="color:' + INK + '">{}</b><br>{}<br>{}</td><td align="right" style="padding:12px 0;border-top:1px solid ' + RULE + '">{}</td></tr>')
    return format_html('<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:4px 0 24px">{}</table>',
                       format_html_join('', line, ((name, job, when, button(link, label)) for name, job, when, link in rows)))


def sample(key, name):
    """Invented details for the preview and for tests."""
    start = (timezone.now().astimezone(LOCAL) + timedelta(days=3)).replace(hour=11, minute=0)
    link = 'https://meet.google.com/abc-defg-hij'
    form = web_address('/recruitment')
    overdue = key.startswith('feedback_overdue')
    return {
        'joining_date': day_only(start), 'due_date': day_only(start), 'company_email': 'asha.sharma@' + (settings.GOOGLE_ALLOWED_DOMAINS or ('example.com',))[0],
        'password_step': 'The first button shows your first password, once', 'sign_in_link': web_address('/welcome'),
        'recipient_name': 'Asha' if key.startswith('onboarding_') else 'Asha Sharma' if key.endswith('_candidate') else name, 'candidate_name': 'Asha Sharma', 'job_title': 'Research Associate',
        'round_name': 'Round 1', 'date': day(start), 'start_time': clock(start), 'end_time': clock(start + timedelta(hours=1)),
        'old_date': day(start - timedelta(days=1)), 'old_start_time': clock(start + timedelta(hours=4)),
        'meeting_details': meeting_block('google_meet', link), 'meeting_link': link, 'interviewer_names': 'Rohan Mehta and Neha Patel',
        'hr_name': 'Kavya Joshi', 'reason': 'The interviewer is travelling', 'notice': 'This interview has been cancelled.', 'portal_link': form,
        'pending_count': '2', 'hours': '24', 'document_list': list_block(['PAN card', 'Relieving letter']), 'feedback_list': feedback_block([
            ('Asha Sharma', 'Research Associate, Round 1', day(start - timedelta(days=6)) + (', with Rohan Mehta' if overdue else ''), form),
            ('Vikram Rao', 'Campaign Analyst, Round 2', day(start - timedelta(days=7)) + (', with Neha Patel' if overdue else ''), form)],
            'See candidate' if overdue else 'Give feedback'),
    }


def current(key, saved):
    """What is sent now: the admin's version, or the built-in one."""
    _, _, _, subject, html = EMAILS[key]
    custom = saved is not None and saved['html'] is not None
    return {'subject': saved['subject'] if custom else subject, 'html': saved['html'] if custom else html, 'is_custom': custom,
            'is_active': saved is None or saved['is_active'], 'updated_at': saved and saved['updated_at'], 'id': saved and saved['id']}


def compose(key, values):
    """One finished email, or None when an admin switched this one off."""
    template = current(key, queries.get(key))
    if not template['is_active']:
        return None
    return fill(template['subject'], template['html'], values) | {'template_id': template['id']}


def describe(key, saved):
    name, reader, fields, subject, html = EMAILS[key]
    return {**current(key, saved), 'key': key, 'name': name, 'reader': reader, 'default_subject': subject, 'default_html': html,
            'placeholders': [{'name': field, 'label': label, 'in_subject': field not in BLOCKS} for field, label in LABELS.items() if field in fields]}


def validated(key, subject, html):
    fields = found(EMAILS.get(key), 'Email')[2]
    if key == SIGN_IN:
        check(subject, html, fields=fields, blocks=BLOCKS, needs={'sign_in_link'}, missing='Include {{sign_in_link}}, or new joiners cannot sign in')
    else:
        check(subject, html, fields=fields, blocks=BLOCKS, needs=MEETING & fields,
              missing='Include {{meeting_details}} or {{meeting_link}}, or people cannot join the interview')


def catalog(actor):
    require_permission(actor, P.TEMPLATES_READ)
    saved = queries.saved()
    return [describe(key, saved.get(key)) for key in EMAILS if is_on() or not key.startswith('onboarding_')]


@write_transaction
def save(actor, key, payload):
    actor = current_actor(actor)
    require_permission(actor, P.TEMPLATES_UPDATE)
    validated(key, payload.subject, payload.html)
    if key == SIGN_IN and not payload.is_active:
        raise HttpError(400, 'New joiners need this email to sign in, so it cannot be switched off')
    name, reader, _, subject, html = EMAILS[key]
    # Nothing is stored for the built-in design, so later improvements to it still arrive.
    custom = (payload.subject, payload.html) != (subject, html)
    row = queries.save(key, name=f'{name} ({reader})', subject=payload.subject, html=payload.html if custom else None,
                       is_active=payload.is_active, actor_id=actor.id)
    record_event(actor_id=actor.id, action='email_templates.changed', entity='email_templates', entity_id=row['id'],
                 old_value={}, new_value={'email': key, 'custom': custom, 'is_active': payload.is_active})
    return describe(key, row)


def preview(actor, key, payload):
    require_permission(actor, P.TEMPLATES_UPDATE)
    validated(key, payload.subject, payload.html)
    page = fill(payload.subject, payload.html, sample(key, actor.name))
    return {'subject': page['subject'], 'html': page['body_html']}


def send_test(actor, key, payload):
    """Only ever to the person who asks for it."""
    require_permission(actor, P.TEMPLATES_UPDATE)
    validated(key, payload.subject, payload.html)
    page = fill(payload.subject, payload.html, sample(key, actor.name))
    enqueue(dedupe_key=f'template_test:{uuid4()}', application_id=None, created_by=actor.id, channel='email', to_email=actor.email,
            subject=f"[Test] {page['subject']}", body=page['body'], body_html=page['body_html'], data={'kind': 'template_test'})
    return {'sent_to': actor.email}

"""Send queued email and Slack messages. Nothing here runs inside a database transaction."""
import logging
import re
from smtplib import SMTPException, SMTPRecipientsRefused

from django.conf import settings
from django.core.mail import EmailMultiAlternatives

from apps.common.queries import messaging as queries
from apps.common.services.email_html import letter, render
from apps.common.services.formatting import to_text
from apps.common.services.messaging import web_address
from apps.hrms.services.email_answers import answer_links
from apps.recruitment.integrations.http import ProviderError, body, call

logger = logging.getLogger(__name__)
# Older alerts no longer help, and turning delivery on must not send months of them at once.
MAX_AGE_DAYS = 7
MAX_DELAY_MINUTES = 60
# These concern one person. Every other Slack error affects all messages, such as a wrong token.
SLACK_RECIPIENT_ERRORS = {'users_not_found', 'user_not_found', 'user_disabled', 'channel_not_found'}


def text(message):
    if message['data'].get('formatted'):
        return to_text(message['body'])
    link = message['data'].get('link')
    if link and settings.SITE_URL:
        return f"{message['body']}\n\n{web_address(link)}"
    return message['body']


def html_page(message):
    """The HTML version and what it adds to the text: a letter to a candidate, or a leave email."""
    if message['data'].get('formatted'):
        return letter(message['body']), ''
    return leave_page(message)


def leave_page(message):
    """The same message with its dates and buttons, for leave emails. Mail programs that show no HTML use the text."""
    data = message['data']
    if 'details' not in data or not settings.SITE_URL:
        return None, ''
    answers = [(label, web_address(path)) for label, path in answer_links(data)]
    buttons = [*answers, ('Open in the intranet', web_address(data['link']))] if not answers else answers
    note = 'Reject asks you for a reason first. You may have to sign in.' if answers else ''
    page = render(title=message['subject'], body=message['body'], details=data['details'], buttons=buttons, note=note)
    return page, ''.join(f'\n\n{label}: {address}' for label, address in answers)


def send_email(message):
    to, cc, subject, content = [message['to_email']], message['cc_emails'], message['subject'], text(message)
    page, answers = html_page(message)
    content += answers
    if settings.EMAIL_REDIRECT_TO:
        subject = f"[For {message['to_email']}] {subject}"
        if cc:
            content += f"\n\nCopied: {', '.join(cc)}"
        to, cc = list(settings.EMAIL_REDIRECT_TO), []
    email = EmailMultiAlternatives(
        # Names in a subject may contain line breaks, which mail headers do not allow.
        subject=' '.join(subject.split()), body=content, from_email=settings.EMAIL_FROM, to=to, cc=cc,
        # The same ID on a repeated attempt lets mail programs recognise a duplicate.
        headers={'Message-ID': f"<{message['id']}@{settings.EMAIL_FROM.rpartition('@')[2].rstrip('>')}>"},
    )
    if page is not None:
        email.attach_alternative(page, 'text/html')
    try:
        email.send()
    except SMTPRecipientsRefused as exc:
        permanent = all(code >= 500 for code, _ in exc.recipients.values())
        raise ProviderError('email_address_refused', retryable=not permanent) from exc
    except (SMTPException, OSError) as exc:
        raise ProviderError('email_unavailable') from exc


def slack(method, **values):
    data = body('slack', call('slack', 'POST', f'https://slack.com/api/{method}', data=values,
                              headers={'Authorization': f'Bearer {settings.SLACK_BOT_TOKEN}'}))
    if data.get('ok') is not True:
        error = str(data.get('error'))
        code = error if re.fullmatch('[a-z_]{1,60}', error) else 'invalid_response'
        raise ProviderError(f'slack_{code}', retryable=code not in SLACK_RECIPIENT_ERRORS)
    return data


def send_slack(message):
    user = slack('users.lookupByEmail', email=message['to_email']).get('user')
    if not isinstance(user, dict) or not user.get('id'):
        raise ProviderError('slack_invalid_response')
    escaped = text(message).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
    slack('chat.postMessage', channel=user['id'], text=escaped, unfurl_links='false')


def senders():
    ready = {}
    if settings.SMTP_HOST and settings.EMAIL_FROM:
        ready['email'] = send_email
    if settings.SLACK_BOT_TOKEN:
        ready['slack'] = send_slack
    return ready


def send_pending(limit=50):
    """Return how many messages were sent, postponed and failed."""
    counts = {'sent': 0, 'postponed': 0, 'failed': 0}
    for channel, send in senders().items():
        counts['failed'] += queries.expire(channel, MAX_AGE_DAYS)
        for _ in range(limit):
            message = queries.claim(channel)
            if message is None:
                break
            try:
                send(message)
            except Exception as exc:  # One faulty message must not stop the others.
                if not isinstance(exc, ProviderError):
                    logger.error('Message delivery error %s for %s', type(exc).__name__, message['id'])
                    exc = ProviderError('unexpected_error', retryable=False)
                if not exc.retryable:
                    queries.finish(message, 'failed', error=exc.code)
                    counts['failed'] += 1
                    continue
                delay = min(2 ** min(message['attempts'] - 1, 10), MAX_DELAY_MINUTES)
                queries.finish(message, 'queued', error=exc.code, delay_minutes=delay)
                counts['postponed'] += 1
                break  # The service is unavailable, so leave the rest for the next run.
            queries.finish(message, 'sent')
            counts['sent'] += 1
    return counts

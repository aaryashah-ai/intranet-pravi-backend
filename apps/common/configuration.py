"""Startup checks for message delivery."""
from urllib.parse import urlsplit


def validate_delivery(values):
    if values['SMTP_SECURITY'] not in ('starttls', 'ssl'):
        raise RuntimeError('SMTP_SECURITY must be starttls or ssl.')
    if values['SMTP_HOST'] and not values['EMAIL_FROM']:
        raise RuntimeError('EMAIL_FROM must be set when SMTP_HOST is set.')
    if values['SMTP_HOST'] or values['SLACK_BOT_TOKEN']:
        # Links in messages carry people straight to private pages.
        address = urlsplit(values['SITE_URL'])
        if address.scheme != 'https' or not address.hostname or address.path or address.query:
            raise RuntimeError('SITE_URL must be the https address of the intranet, with no path.')

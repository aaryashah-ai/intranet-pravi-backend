"""A new company address is at the company's domain.

firstname.lastname is only what gets filled in: whoever adds somebody may write another name before the @.
It is checked where an address is made. Accounts that already exist keep theirs and sign in as before.
"""
import re
import unicodedata

from django.conf import settings


def simple(text):
    """Ascii letters and digits: é becomes e, and signs that mail systems dislike go away."""
    plain = unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode().lower()
    return re.sub(r'[^a-z0-9]', '', plain)


def company_domain():
    return settings.GOOGLE_WORKSPACE_DOMAIN or next(iter(settings.GOOGLE_ALLOWED_DOMAINS), '')


def first_and_last(full_name):
    """"ananya.rao", or None when the name does not have two words that an address can be made of."""
    words = [word for word in map(simple, full_name.split()) if word]
    return f'{words[0]}.{words[-1]}' if len(words) > 1 else None


def problem(email):
    """Why this address cannot be used, or ''."""
    local, _, domain = email.partition('@')
    if domain == company_domain() and re.fullmatch(r'[a-z0-9]+(?:[._-][a-z0-9]+)*', local):
        return ''
    return f'The company email must end with @{company_domain()}, with letters, numbers and dots before it'

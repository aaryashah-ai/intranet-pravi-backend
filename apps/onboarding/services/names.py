"""A company address from a name."""
import re
import unicodedata


def simple(text):
    """Ascii letters and digits: é becomes e, and signs that mail systems dislike go away."""
    plain = unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode().lower()
    return re.sub(r'[^a-z0-9]', '', plain)


def split_name(full_name):
    """First and last name for Google, which needs both."""
    words = full_name.split()
    return (words[0], words[-1]) if len(words) > 1 else (words[0], words[0])


def suggested_address(full_name, domain, is_used):
    words = [word for word in map(simple, full_name.split()) if word]
    if not words:
        return None
    base = f'{words[0]}.{words[-1]}' if len(words) > 1 else words[0]
    for number in ('', *range(2, 50)):
        email = f'{base}{number}@{domain}'
        if not is_used(email):
            return email
    return None


def download_name(person_name, file):
    """"dhruvagarwal.pancard.pdf": whose it is and what it is, whatever the file was called when it was uploaded."""
    def joined(text):
        return ''.join(c for c in text.lower() if c.isalnum() or unicodedata.category(c).startswith('M'))
    ends = {'application/pdf': 'pdf', 'image/jpeg': 'jpg', 'image/png': 'png'}
    number = [str(file['number'])] if file['number'] > 1 else []
    return '.'.join([joined(person_name) or 'newjoiner', joined(file['label']) or 'document', *number, ends.get(file['mime_type'], 'bin')])

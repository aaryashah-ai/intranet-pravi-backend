"""Checks and fills in the HTML of automatic emails, which admins write themselves."""
import re
from html.parser import HTMLParser

from django.utils.html import escape
from django.utils.safestring import SafeString
from ninja.errors import HttpError

from apps.common.services.email_html import LOGO_ID

TOKEN = re.compile(r'{{\s*([a-z_]+)\s*}}')
# Mail programs remove these, or warn about the email.
FORBIDDEN = {'script', 'iframe', 'frame', 'object', 'embed', 'form', 'input', 'button', 'textarea', 'select', 'base', 'svg'}
ADDRESSES = {'href', 'src', 'background', 'action', 'poster'}
BLOCKS = {'p', 'div', 'h1', 'h2', 'h3', 'h4', 'table', 'ul', 'ol', 'blockquote'}
HIDDEN = {'style', 'head', 'title', 'script'}


class Checker(HTMLParser):
    def handle_starttag(self, tag, attrs):
        if tag in FORBIDDEN:
            raise HttpError(400, f'Emails cannot contain <{tag}>')
        for name, value in attrs:
            address = re.sub(r'\s', '', value or '').lower()
            if name.startswith('on'):
                raise HttpError(400, f'Emails cannot contain the attribute {name}')
            if name == 'http-equiv' and address == 'refresh':
                raise HttpError(400, 'Emails cannot send people to another page by themselves')
            if name in ADDRESSES and address.startswith(('javascript:', 'vbscript:', 'data:')):
                raise HttpError(400, 'Pictures and links need an https address. Pictures pasted into the HTML do not show in Gmail')
            if tag == 'img' and name == 'src' and not address.startswith(('https://', '{{')) and address != f'cid:{LOGO_ID}':
                raise HttpError(400, 'Pictures need a public https address')


def check(subject, html, *, fields, blocks, needs=()):
    """Refuse what would not arrive, and details this reader must not see."""
    if '\n' in subject or '\r' in subject:
        raise HttpError(400, 'Email subjects cannot contain newlines')
    for text, allowed in ((subject, fields - blocks), (html, fields)):
        unknown = sorted(set(TOKEN.findall(text)) - allowed)
        if unknown:
            raise HttpError(400, f'{{{{{unknown[0]}}}}} cannot be used {"in this subject" if text is subject else "in this email"}')
        # Braces of CSS are fine. Two opening ones are always meant as a placeholder.
        if '{{' in TOKEN.sub('', text):
            raise HttpError(400, 'A placeholder is not written correctly. Write it like {{candidate_name}}')
    if needs and not set(needs) & set(TOKEN.findall(html)):
        raise HttpError(400, 'Include {{meeting_details}} or {{meeting_link}}, or people cannot join the interview')
    checker = Checker()
    checker.feed(html)
    checker.close()


class TextMaker(HTMLParser):
    """The same email in plain text, with the address behind each link."""

    def __init__(self):
        super().__init__()
        self.parts, self.hidden, self.link, self.link_text = [], 0, None, ''

    def handle_starttag(self, tag, attrs):
        if tag in HIDDEN:
            self.hidden += 1
        elif tag in BLOCKS:
            self.parts.append('\n\n')
        elif tag in ('br', 'tr', 'li'):
            self.parts.append('\n')
        elif tag in ('td', 'th'):
            self.parts.append(' ')
        elif tag == 'a':
            self.link, self.link_text = dict(attrs).get('href'), ''

    def handle_startendtag(self, tag, attrs):
        if tag not in HIDDEN:
            self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag in HIDDEN:
            self.hidden = max(0, self.hidden - 1)
        elif tag in BLOCKS:
            self.parts.append('\n\n')
        elif tag == 'a' and self.link:
            if self.link.startswith('http') and self.link_text.strip() != self.link:
                self.parts.append(f': {self.link}')
            self.link = None

    def handle_data(self, data):
        if not self.hidden:
            text = re.sub(r'\s+', ' ', data)
            self.link_text += text
            self.parts.append(text)


def plain_text(html):
    maker = TextMaker()
    maker.feed(html)
    maker.close()
    lines = [' '.join(line.split()) for line in ''.join(maker.parts).split('\n')]
    return re.sub(r'\n{3,}', '\n\n', '\n'.join(lines)).strip()


def fill(subject, html, values):
    """Values are escaped, because candidates type their own name. Only blocks we build ourselves are SafeString."""
    text = {key: '' if value is None else value for key, value in values.items()}
    page = TOKEN.sub(lambda match: text[match[1]] if isinstance(text[match[1]], SafeString) else escape(text[match[1]]), html)
    title = ' '.join(TOKEN.sub(lambda match: str(text[match[1]]), subject).split())
    return {'subject': title, 'body': plain_text(page) or title, 'body_html': str(page)}

"""Uploaded files: the checks and the response headers shared by résumés and leave documents."""
import hashlib
import hmac
import io
import logging
import re

from django.http import FileResponse
from ninja.errors import HttpError
from pypdf import PdfReader

logger = logging.getLogger(__name__)


def clean_name(name):
    """The file's own name, without a folder or characters that are unsafe in a header."""
    return re.sub(r'[^\w. ()-]', '_', name.replace('\\', '/').rsplit('/', 1)[-1])


def check_pdf(content):
    """Raise ValueError, or an error from pypdf, unless this is a readable PDF without a password."""
    if not content.startswith(b'%PDF-') or b'%%EOF' not in content[-1024:]:
        raise ValueError('Not a PDF')
    reader = PdfReader(io.BytesIO(content), strict=True)
    if reader.is_encrypted or '/Root' not in reader.trailer:
        raise ValueError('Encrypted or invalid PDF')


def check_unchanged(content, sha256, label):
    if not hmac.compare_digest(hashlib.sha256(content).hexdigest(), sha256 or ''):
        logger.error('%s failed its integrity check', label)
        raise HttpError(500, 'The stored file failed its integrity check')


def file_response(content, *, name, mime_type, download):
    """Send a private file. The browser may show it but never run anything inside it."""
    response = FileResponse(io.BytesIO(content), content_type=mime_type, as_attachment=download, filename=name)
    response['Content-Security-Policy'] = "sandbox; default-src 'none'; frame-ancestors 'self'"
    response['Referrer-Policy'] = 'no-referrer'
    return response

"""Bounded type inspection only: never render, execute or extract uploaded documents."""
import io
import re
import zipfile
from pathlib import PurePosixPath
from xml.etree import ElementTree

import olefile
from ninja.errors import HttpError
from pypdf import PdfReader
from pypdf.errors import PyPdfError

MAX_BYTES = 5 * 1024 * 1024
MIME = {'.pdf': 'application/pdf', '.doc': 'application/msword',
        '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'}


def inspect_resume(upload):
    if upload.size is None or not 0 < upload.size <= MAX_BYTES:
        raise HttpError(400, 'Resume must be between 1 byte and 5 MB')
    content = upload.read(MAX_BYTES + 1)
    if not content or len(content) > MAX_BYTES:
        raise HttpError(400, 'Resume must be between 1 byte and 5 MB')
    name = upload.name.replace('\\', '/').rsplit('/', 1)[-1]
    name = re.sub(r'[^\w. ()-]', '_', name)[:180]
    extension = PurePosixPath(name).suffix.lower()
    if extension not in MIME:
        raise HttpError(400, 'Only PDF, DOC and DOCX resumes are accepted')
    try:
        if extension == '.pdf':
            if not content.startswith(b'%PDF-') or b'%%EOF' not in content[-1024:]:
                raise ValueError('Not a PDF')
            reader = PdfReader(io.BytesIO(content), strict=True)
            if reader.is_encrypted or '/Root' not in reader.trailer:
                raise ValueError('Encrypted or invalid PDF')
        elif extension == '.doc':
            with olefile.OleFileIO(io.BytesIO(content), raise_defects=olefile.DEFECT_INCORRECT) as document:
                if not document.exists('WordDocument') or not (document.exists('0Table') or document.exists('1Table')):
                    raise ValueError('Not a Word document')
                if document.openstream('WordDocument').read(2) != b'\xec\xa5':
                    raise ValueError('Invalid Word header')
        else:
            with zipfile.ZipFile(io.BytesIO(content)) as document:
                members = document.infolist()
                names = [member.filename for member in members]
                if len(members) > 1000 or len(set(names)) != len(names):
                    raise ValueError('Invalid package')
                if sum(member.file_size for member in members) > 25 * 1024 * 1024:
                    raise ValueError('Expanded package too large')
                if any(member.flag_bits & 1 or member.compress_type not in (0, 8) for member in members):
                    raise ValueError('Unsupported ZIP compression or encryption')
                if any(name.startswith('/') or '..' in PurePosixPath(name).parts or '\\' in name for name in names):
                    raise ValueError('Invalid package path')
                if any('vbaproject' in name.lower() for name in names):
                    raise ValueError('Macro-enabled packages are refused')
                if 'word/document.xml' not in names or '[Content_Types].xml' not in names:
                    raise ValueError('Not a Word package')
                info = document.getinfo('[Content_Types].xml')
                if info.file_size > 128 * 1024:
                    raise ValueError('Metadata too large')
                metadata = document.read(info)
                if b'\x00' in metadata or b'<!DOCTYPE' in metadata.upper() or b'<!ENTITY' in metadata.upper():
                    raise ValueError('Unsafe XML')
                root = ElementTree.fromstring(metadata)
                if not any(node.get('PartName') == '/word/document.xml' and node.get('ContentType') ==
                           'application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml'
                           for node in root):
                    raise ValueError('Incorrect Word content type')
    except (ValueError, OSError, KeyError, RuntimeError, RecursionError, zipfile.BadZipFile,
            ElementTree.ParseError, PyPdfError, EOFError) as exc:
        raise HttpError(400, 'Resume content does not match a supported, unencrypted document') from exc
    return name, MIME[extension], content

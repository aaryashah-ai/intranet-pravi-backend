"""Reads the text of the resumes in a ZIP. Runs as a program of its own, never inside the web server.

A resume comes from outside, and a damaged or hostile one can keep a PDF reader busy or fill the memory. Here that only
ends this program: services/resume_zips.py stops it after a while and keeps what it has read until then.

Standard input is the ZIP, already checked. The arguments are the positions of the resumes in it. Every resume gives one
line of JSON with its position and the start of its text.
"""
import html
import io
import json
import re
import sys
import zipfile

MAX_PAGES = 3
MAX_CHARS = 20_000
MAX_XML = 8 * 1024 * 1024
HEADING = re.compile(r'(?im)^[^\w\n]*((?:(?:work|professional) )?experience|employment(?: history)?|work history|education|(?:technical |key )?skills)[^\w\n]*$')
MAX_MEMORY = 256 * 1024 * 1024  # The server gives the whole backend 512 MB.


def pdf_text(content):
    from pypdf import PdfReader
    parts = []
    for page in PdfReader(io.BytesIO(content)).pages[:MAX_PAGES]:
        parts.append(page_text(page))
        # The address is often only behind an icon.
        for note in page.get('/Annots') or []:
            uri = str((note.get_object().get('/A') or {}).get('/URI', ''))
            if uri.lower().startswith('mailto:'):
                parts.append(uri[7:].split('?')[0])
    return '\n'.join(parts)


def page_text(page):
    # Some fonts have a tab where the page shows a space.
    text = (page.extract_text() or '').replace('\t', ' ')
    if not has_empty_heading(text):
        return text
    # Some resume makers write all the headings first and the rest after them. Then where things stand on the page tells the order.
    try:
        placed = page.extract_text(extraction_mode='layout') or ''
    except Exception:  # The text as it came is still of use.
        return text
    placed = re.sub(r'\n\s*', '\n', placed.strip())
    headings = {found.lower() for found in HEADING.findall(text)}
    return placed if headings <= {found.lower() for found in HEADING.findall(placed)} and not has_empty_heading(placed) else text


def has_empty_heading(text):
    lines = [line for line in text.splitlines() if line.strip()]
    return any(HEADING.match(line) and HEADING.match(after) for line, after in zip(lines, lines[1:]))


def docx_text(content):
    with zipfile.ZipFile(io.BytesIO(content)) as document:
        # Contact details are often in the header of the page.
        names = [name for name in document.namelist() if re.fullmatch(r'word/header\d*\.xml', name)] + ['word/document.xml']
        parts = []
        for name in names:
            with document.open(name) as part:
                parts.append(part.read(MAX_XML).decode('utf-8', 'ignore'))
    # Only the tags are removed. The XML is never parsed, so it cannot refer to anything.
    text = re.sub(r'</w:p>|<w:br[^>]*>|<w:tab[^>]*>', '\n', '\n'.join(parts))
    return html.unescape(re.sub(r'<[^>]+>', '', text))


READERS = {'.pdf': pdf_text, '.docx': docx_text}


def main():
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (MAX_MEMORY, MAX_MEMORY))
    except ImportError:  # Windows, only on a laptop.
        pass
    with zipfile.ZipFile(io.BytesIO(sys.stdin.buffer.read())) as archive:
        members = archive.infolist()
        for position in map(int, sys.argv[1:]):
            member = members[position]
            read = READERS.get('.' + member.filename.rsplit('.', 1)[-1].lower())
            try:
                text = read(archive.read(member)) if read else ''
            except Exception:  # Whatever is wrong with one resume, HR types its details and the others are read.
                text = ''
            print(json.dumps([position, text[:MAX_CHARS]]), flush=True)


if __name__ == '__main__':
    main()

"""The text of one résumé, read by the same separate program that reads the résumés of a ZIP."""
import io
import zipfile
from pathlib import PurePosixPath

from apps.common.services.files import check_unchanged
from apps.recruitment.services.resume_zips import read_texts


def text_of(resume):
    """Empty when there is nothing to read, as in a scan. Can take a while, so never call it inside a transaction."""
    content = bytes(resume['content'])
    check_unchanged(content, resume['content_sha256'], f"Resume {resume['id']}")
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_STORED) as target:
        target.writestr('resume' + PurePosixPath(resume['file_name']).suffix.lower(), content)
    return read_texts(archive.getvalue(), [0]).get(0, '').strip()

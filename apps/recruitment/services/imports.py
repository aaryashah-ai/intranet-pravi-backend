import csv
import hashlib
import io
import zipfile
from pathlib import PurePosixPath

from defusedxml.common import DefusedXmlException
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from ninja.errors import HttpError
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from pydantic import ValidationError

from apps.common import permissions as P
from apps.common.authorization import require_permission
from apps.common.phone import indian_mobile
from apps.common.services.audit import record_event
from apps.common.services.actors import current_actor
from apps.people.services.common import found, today, write_transaction
from apps.recruitment.api.workflow_schemas import ImportRow
from apps.recruitment.queries import candidates, imports as queries, jobs
from apps.recruitment.services.commands import once

MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 500
FIELDS = tuple(ImportRow.model_fields)


def read_sheet(upload):
    content = upload.read(MAX_BYTES + 1)
    if not content or len(content) > MAX_BYTES:
        raise HttpError(400, 'Import file must be between 1 byte and 2 MiB')
    extension = PurePosixPath(upload.name).suffix.lower()
    try:
        if extension == '.csv':
            rows = []
            for row in csv.reader(io.StringIO(content.decode('utf-8-sig')), strict=True):
                rows.append(row)
                if len(rows) > MAX_ROWS + 1:
                    raise HttpError(400, 'Import at most 500 rows per file')
        elif extension == '.xlsx':
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                members = archive.infolist()
                names = [entry.filename for entry in members]
                if (len(members) > 1000 or sum(entry.file_size for entry in members) > 10 * 1024 * 1024
                        or len(names) != len(set(names)) or any(entry.flag_bits & 1 or entry.compress_type not in (0,8) for entry in members)
                        or any('vbaproject' in name.lower() or name.startswith('/') or '\\' in name or '..' in PurePosixPath(name).parts for name in names)
                        or any(entry.file_size > 2 * 1024 * 1024 for entry in members if entry.filename != 'xl/worksheets/sheet1.xml')):
                    raise HttpError(400, 'Unsafe or oversized spreadsheet package')
            workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=False, keep_links=False)
            try:
                if len(workbook.worksheets) != 1:
                    raise HttpError(400, 'Use a workbook containing exactly one worksheet')
                worksheet = workbook.worksheets[0]
                if (worksheet.max_row or 0) > MAX_ROWS + 1 or (worksheet.max_column or 0) > len(FIELDS):
                    raise HttpError(400, 'Spreadsheet exceeds row or column limits')
                rows = []
                # Reset untrusted dimensions; bound iteration independently of the worksheet metadata.
                worksheet.reset_dimensions()
                for row in worksheet.iter_rows(max_col=len(FIELDS)+1):
                    if any(cell.value is not None for cell in row[len(FIELDS):]) or len(rows) >= MAX_ROWS + 1:
                        raise HttpError(400, 'Spreadsheet exceeds row or column limits')
                    if any(cell.data_type == 'f' for cell in row):
                        raise HttpError(400, 'Formula cells are not accepted; paste values first')
                    rows.append([str(cell.value) if cell.value is not None else '' for cell in row])
            finally:
                workbook.close()
        else:
            raise HttpError(400, 'Use a UTF-8 CSV or XLSX file')
    except (UnicodeError, csv.Error, zipfile.BadZipFile, InvalidFileException, DefusedXmlException,
            ValueError, KeyError, OSError, SyntaxError) as exc:
        raise HttpError(400, 'The import file is not a readable CSV or XLSX spreadsheet') from exc
    if not rows:
        raise HttpError(400, 'The spreadsheet is empty')
    if extension == '.xlsx':
        while rows[0] and rows[0][-1] == '':
            rows[0].pop()
        width = len(rows[0])
        rows = [rows[0], *(row[:width] if not any(row[width:]) else row for row in rows[1:])]
    header = [str(value).strip().lower() for value in rows[0]]
    if (not {'full_name', 'email'} <= set(header) or len(header) != len(set(header))
            or set(header) - set(FIELDS)):
        raise HttpError(400, 'Use unique supported headers, including full_name and email')
    parsed = []
    for number, row in enumerate(rows[1:], 2):
        if not any(str(value).strip() for value in row):
            continue
        if len(row) != len(header):
            parsed.append((number, None, 'Column count does not match headers'))
            continue
        values = {key: value.strip() for key, value in zip(header, row) if value.strip()}
        try:
            data = ImportRow(**values)
            validate_email(data.email)
        except ValidationError as exc:
            fields = sorted({str(error['loc'][0]) for error in exc.errors()})
            parsed.append((number, None, 'Invalid fields: ' + ', '.join(fields)))
        except DjangoValidationError:
            parsed.append((number, None, 'Invalid fields: email'))
        else:
            values = data.model_dump()
            values['email'] = data.email.lower()
            if data.phone:
                values['phone'] = indian_mobile(data.phone)
                if values['phone'] is None:
                    parsed.append((number, None, 'Invalid fields: phone'))
                    continue
            parsed.append((number, values, None))
    if not parsed:
        raise HttpError(400, 'The spreadsheet has no candidate rows')
    return parsed, hashlib.sha256(content).hexdigest()


def import_file(actor, job_id, request_id, dry_run, upload):
    require_permission(actor, P.CANDIDATES_CREATE)
    rows, digest = read_sheet(upload)
    result = persist(actor, job_id, request_id, dry_run, rows, digest)
    emails = {number: values['email'] for number, values, _ in rows if values}
    # Transient response only. Idempotency records and audits do not retain spreadsheet PII.
    return {**result, 'rows': [{**row, 'email': emails.get(row['row'])} for row in result['rows']]}


@write_transaction
def persist(actor, job_id, request_id, dry_run, rows, digest):
    actor = current_actor(actor)
    require_permission(actor, P.CANDIDATES_CREATE)
    found(jobs.get(job_id), 'Job')
    def run():
        seen, report, imported = set(), [], 0
        day = today()
        try:
            delete_after = day.replace(year=day.year + 3)
        except ValueError:
            delete_after = day.replace(year=day.year + 3, day=28)
        for number, values, error in rows:
            if error:
                report.append(dict(row=number, status='invalid', error=error))
                continue
            email = values['email']
            if email in seen or candidates.find(email):
                report.append(dict(row=number, status='duplicate'))
                continue
            seen.add(email)
            if dry_run:
                report.append(dict(row=number, status='ready'))
                continue
            candidate = candidates.create(values, delete_after)
            if candidate is None:
                report.append(dict(row=number, status='duplicate'))
                continue
            application_id = queries.insert_application(candidate['id'], job_id, actor.id)
            record_event(actor_id=actor.id, action='applications.imported', entity='applications', entity_id=application_id,
                         old_value={}, new_value={'job_id': str(job_id), 'step': 'applied', 'channel': 'import'})
            imported += 1
            report.append(dict(row=number, status='imported'))
        return dict(dry_run=dry_run, imported=imported, rows=report)
    if dry_run:
        return run()
    return once(actor, 'import', request_id, {'job_id': str(job_id), 'digest': digest}, run)

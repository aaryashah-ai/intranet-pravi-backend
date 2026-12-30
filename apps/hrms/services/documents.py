"""Supporting documents on leave requests, such as a medical certificate."""

from __future__ import annotations

from pathlib import PurePosixPath
from uuid import UUID

from ninja.errors import HttpError
from pypdf.errors import PyPdfError

from apps.common.authentication import AuthenticatedUser
from apps.common.authorization import has_permission
from apps.common.services.audit import audited_transaction, record_event
from apps.common.services.files import check_pdf, check_unchanged, clean_name
from apps.hrms.queries import documents as document_queries
from apps.hrms.queries import employees as employee_queries
from apps.hrms.queries import requests as request_queries
from apps.hrms.services.leave_rules import ANNUAL_LEAVE, LEAVE_MANAGE_PERMISSION

MAX_BYTES = 5 * 1024 * 1024
MAX_DOCUMENTS = 5
MIME_TYPES = {
    ".pdf": "application/pdf", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
}


def _viewer(actor: AuthenticatedUser) -> dict:
    employee = employee_queries.get_employee_by_user_id(actor.id)
    return {
        "viewer_employee_id": employee["id"] if employee is not None else None,
        "sees_all": has_permission(actor, LEAVE_MANAGE_PERMISSION),
    }


def attach_documents(actor: AuthenticatedUser, rows: list[dict]) -> list[dict]:
    """Add to each request the documents this person may open."""
    by_request: dict[UUID, list[dict]] = {row["id"]: [] for row in rows}
    if rows:
        for document in document_queries.list_documents(list(by_request), **_viewer(actor)):
            by_request[document["request_id"]].append(document)
    return [{**row, "documents": by_request[row["id"]]} for row in rows]


def inspect_document(upload) -> tuple[str, str, bytes]:
    """Check size and type. The file is never rendered or run."""
    content = upload.read(MAX_BYTES + 1)
    if not 0 < len(content) <= MAX_BYTES:
        raise HttpError(400, "A document must be between 1 byte and 5 MB")
    name = clean_name(upload.name or "")
    extension = PurePosixPath(name).suffix.lower()
    mime_type = MIME_TYPES.get(extension)
    if mime_type is None:
        raise HttpError(400, "Only PDF, JPG and PNG documents are accepted")
    try:
        if mime_type == "application/pdf":
            check_pdf(content)
        elif mime_type == "image/png":
            if not content.startswith(b"\x89PNG\r\n\x1a\n") or b"IEND" not in content[-1024:]:
                raise ValueError("Not a PNG")
        elif not content.startswith(b"\xff\xd8\xff") or b"\xff\xd9" not in content:
            raise ValueError("Not a JPG")
    except (ValueError, OSError, KeyError, RuntimeError, RecursionError, PyPdfError, EOFError) as exc:
        raise HttpError(400, "This file is damaged, has a password, or is not the type its name says") from exc
    # A long name keeps its ending.
    return name[:-len(extension)][:150] + extension, mime_type, content


def add_document(actor: AuthenticatedUser, *, request_id: UUID, upload) -> dict:
    name, mime_type, content = inspect_document(upload)
    return _save(actor, request_id, name, mime_type, content)


@audited_transaction
def _save(actor: AuthenticatedUser, request_id: UUID, name: str, mime_type: str, content: bytes) -> dict:
    """Only the applicant adds documents, also after approval, because certificates often come later."""
    locked = request_queries.get_leave_request_for_update(request_id)
    if locked is None:
        raise HttpError(404, "Leave request not found")
    employee = employee_queries.get_employee_by_user_id(actor.id)
    if employee is None or employee["id"] != locked["employee_id"] or locked["leave_type"] != ANNUAL_LEAVE:
        raise HttpError(403, "Only the person who asked for this leave can add documents")
    if locked["status"] not in {"pending", "approved"}:
        raise HttpError(409, f"Leave request is already {locked['status']}")
    if document_queries.count_documents(request_id) >= MAX_DOCUMENTS:
        raise HttpError(409, f"A leave request can have at most {MAX_DOCUMENTS} documents")
    created = document_queries.insert_document(
        request_id=request_id, file_name=name, mime_type=mime_type, content=content, uploaded_by=actor.id)
    # The file name can be private, so it stays out of the audit trail.
    record_event(
        actor_id=actor.id,
        action="leave_document.added",
        entity="leave_documents",
        entity_id=created["id"],
        old_value={},
        new_value={"request_id": str(request_id), "mime_type": mime_type, "size_bytes": len(content)},
    )
    return created


def open_document(actor: AuthenticatedUser, *, document_id: UUID) -> dict:
    """The decrypted file. Every time someone other than the applicant opens it, that is recorded."""
    viewer = _viewer(actor)
    document = document_queries.get_document(document_id, **viewer)
    if document is None:
        raise HttpError(404, "Document not found")
    check_unchanged(document["content"], document["content_sha256"], f"Leave document {document_id}")
    if document["employee_id"] != viewer["viewer_employee_id"]:
        _record_opened(actor, document)
    return document


@audited_transaction
def _record_opened(actor: AuthenticatedUser, document: dict) -> None:
    record_event(
        actor_id=actor.id,
        action="leave_document.opened",
        entity="leave_documents",
        entity_id=document["id"],
        old_value={},
        new_value={"request_id": str(document["request_id"])},
    )

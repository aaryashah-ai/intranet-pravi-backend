"""Supporting documents of leave requests. File contents are encrypted here and only read one at a time."""

import hashlib
from uuid import UUID, uuid4

from apps.common.db.queries import fetch_all, fetch_one
from apps.common.security import crypto

# The applicant, the approver, the applicant's manager and team manager, copied colleagues, and leave_requests.read.
# Row-level security repeats this rule in migration 0046.
READABLE = """
    FROM leave_documents AS d
    JOIN leave_requests AS r ON r.id = d.request_id
    JOIN employees AS e ON e.id = r.employee_id
    LEFT JOIN teams AS t ON t.id = e.team_id
    WHERE (%s OR %s::uuid IN (r.employee_id, r.approver_id, e.manager_id, t.manager_id)
        OR EXISTS (SELECT 1 FROM leave_request_cc AS cc WHERE cc.leave_request_id = r.id AND cc.employee_id = %s::uuid))
"""
COLUMNS = "d.id, d.request_id, d.file_name, d.mime_type, d.size_bytes, d.uploaded_at"


def list_documents(request_ids: list[UUID], *, viewer_employee_id: UUID | None, sees_all: bool) -> list[dict]:
    return fetch_all(
        f"SELECT {COLUMNS} {READABLE} AND d.request_id = ANY(%s) ORDER BY d.uploaded_at, d.id",
        (sees_all, viewer_employee_id, viewer_employee_id, request_ids),
    )


def get_document(document_id: UUID, *, viewer_employee_id: UUID | None, sees_all: bool) -> dict | None:
    row = fetch_one(
        f"SELECT {COLUMNS}, d.content_sha256, d.content_enc, r.employee_id {READABLE} AND d.id = %s",
        (sees_all, viewer_employee_id, viewer_employee_id, document_id),
    )
    if row is not None:
        row["content"] = crypto.decrypt_bytes(
            row.pop("content_enc"), table="leave_documents", column="content", row_id=row["id"])
    return row


def insert_document(*, request_id: UUID, file_name: str, mime_type: str, content: bytes, uploaded_by: UUID) -> dict:
    document_id = uuid4()
    return fetch_one(
        """
        INSERT INTO leave_documents (
            id, request_id, file_name, mime_type, size_bytes, content_sha256, content_enc, uploaded_by
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING id, request_id, file_name, mime_type, size_bytes, uploaded_at
        """,
        (
            document_id, request_id, file_name, mime_type, len(content), hashlib.sha256(content).hexdigest(),
            crypto.encrypt_bytes(content, table="leave_documents", column="content", row_id=document_id), uploaded_by,
        ),
    )

"""Parameterized SQL queries for the append-only leave ledger."""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from apps.common.db.queries import fetch_all, fetch_one


def get_employee_balance(employee_id: UUID, *, before_utc: datetime | None = None) -> Decimal:
    if before_utc is None:
        row = fetch_one(
            """
            SELECT COALESCE(SUM(days), 0)::numeric(7, 2) AS balance
            FROM leave_entries
            WHERE employee_id = %s
            """,
            (employee_id,),
        )
    else:
        row = fetch_one(
            """
            SELECT COALESCE(SUM(days), 0)::numeric(7, 2) AS balance
            FROM leave_entries
            WHERE employee_id = %s
              AND created_at < %s
            """,
            (employee_id, before_utc),
        )
    return Decimal(row["balance"]) if row else Decimal("0.00")


def get_employee_pending_days(employee_id: UUID) -> Decimal:
    row = fetch_one(
        """
        SELECT COALESCE(SUM(days), 0)::numeric(7, 2) AS pending_days
        FROM leave_requests
        WHERE employee_id = %s
          AND status = 'pending'
          AND leave_type = 'leave'
        """,
        (employee_id,),
    )
    return Decimal(row["pending_days"]) if row else Decimal("0.00")


def list_ledger_entries(
    *,
    employee_id: UUID,
    year: int | None = None,
    kind: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[dict]:
    clauses = ["le.employee_id = %s"]
    params: list[object] = [employee_id]

    if year is not None:
        clauses.append("(le.created_at AT TIME ZONE 'Asia/Kolkata')::date BETWEEN %s AND %s")
        params.extend((f"{year}-01-01", f"{year}-12-31"))
    if kind is not None:
        clauses.append("le.kind = %s")
        params.append(kind)

    params.extend((limit, offset))
    return fetch_all(
        f"""
        SELECT
            le.id,
            le.employee_id,
            le.days,
            le.kind,
            le.period,
            le.request_id,
            le.note,
            le.created_by,
            le.created_at
        FROM leave_entries AS le
        WHERE {' AND '.join(clauses)}
        ORDER BY le.created_at DESC, le.id DESC
        LIMIT %s OFFSET %s
        """,
        params,
    )


def sum_ledger_entries(employee_ids: list[UUID]) -> list[dict]:
    """The days of each kind of entry for each employee, for summarize_ledger."""
    return fetch_all(
        """
        SELECT employee_id, kind, reversal_of IS NOT NULL AS is_refund, SUM(days) AS days
        FROM leave_entries
        WHERE employee_id = ANY(%s)
        GROUP BY employee_id, kind, reversal_of IS NOT NULL
        """,
        (employee_ids,),
    )


def list_pending_days() -> dict[UUID, Decimal]:
    """Days waiting for approval, by employee, for everyone whose balance the viewer may see. Needs rls_context."""
    return {row["employee_id"]: row["days"] for row in fetch_all("SELECT employee_id, days FROM app_pending_leave()")}


def insert_credit_if_absent(
    *,
    employee_id: UUID,
    days: Decimal,
    period: str,
    overlapping: list[str],
    note: str,
    created_by: UUID,
) -> dict | None:
    """Credit one period, unless a credit already covers part of it. The caller has locked the employee."""
    return fetch_one(
        """
        INSERT INTO leave_entries (employee_id, days, kind, period, note, created_by)
        SELECT %s, %s, 'quarter_credit', %s, %s, %s
        WHERE NOT EXISTS (
            SELECT 1 FROM leave_entries WHERE employee_id = %s AND kind = 'quarter_credit' AND period = ANY(%s)
        )
        ON CONFLICT (employee_id, period) WHERE kind = 'quarter_credit' DO NOTHING
        RETURNING id, employee_id, days, kind, period, created_at
        """,
        (employee_id, days, period, note, created_by, employee_id, overlapping),
    )


def insert_year_end_expiry_if_absent(
    *,
    employee_id: UUID,
    days: Decimal,
    period: str,
    note: str,
    created_by: UUID,
) -> dict | None:
    return fetch_one(
        """
        INSERT INTO leave_entries (employee_id, days, kind, period, note, created_by)
        VALUES (%s, %s, 'year_end_expiry', %s, %s, %s)
        ON CONFLICT (employee_id, period) WHERE kind = 'year_end_expiry' DO NOTHING
        RETURNING id, employee_id, days, kind, period, created_at
        """,
        (employee_id, days, period, note, created_by),
    )


def insert_correction_entry(
    *,
    employee_id: UUID,
    days: Decimal,
    note: str,
    created_by: UUID,
    request_id: UUID | None = None,
    reversal_of: UUID | None = None,
) -> dict:
    row = fetch_one(
        """
        INSERT INTO leave_entries (employee_id, days, kind, period, request_id, note, created_by, reversal_of)
        VALUES (%s, %s, 'correction', NULL, %s, %s, %s, %s)
        RETURNING id, employee_id, days, kind, period, request_id, note, created_by, created_at
        """,
        (employee_id, days, request_id, note, created_by, reversal_of),
    )
    if row is None:
        raise RuntimeError("Failed to insert leave correction entry")
    return row


def insert_leave_taken_if_absent(
    *,
    employee_id: UUID,
    days: Decimal,
    request_id: UUID,
    note: str,
    created_by: UUID,
) -> dict | None:
    """Insert negative leave_taken debit idempotently per request_id."""
    return fetch_one(
        """
        INSERT INTO leave_entries (employee_id, days, kind, period, request_id, note, created_by)
        VALUES (%s, %s, 'leave_taken', NULL, %s, %s, %s)
        ON CONFLICT (request_id) WHERE kind = 'leave_taken' AND request_id IS NOT NULL DO NOTHING
        RETURNING id, employee_id, days, kind, period, request_id, note, created_by, created_at
        """,
        (employee_id, days, request_id, note, created_by),
    )

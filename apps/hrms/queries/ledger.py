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


def list_all_ledger_entries_for_summary(employee_id: UUID) -> list[dict]:
    return fetch_all(
        """
        SELECT kind, days
        FROM leave_entries
        WHERE employee_id = %s
        ORDER BY created_at ASC, id ASC
        """,
        (employee_id,),
    )


def insert_quarter_credit_if_absent(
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
        VALUES (%s, %s, 'quarter_credit', %s, %s, %s)
        ON CONFLICT (employee_id, period) WHERE kind = 'quarter_credit' DO NOTHING
        RETURNING id, employee_id, days, kind, period, created_at
        """,
        (employee_id, days, period, note, created_by),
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
) -> dict:
    row = fetch_one(
        """
        INSERT INTO leave_entries (employee_id, days, kind, period, request_id, note, created_by)
        VALUES (%s, %s, 'correction', NULL, %s, %s, %s)
        RETURNING id, employee_id, days, kind, period, request_id, note, created_by, created_at
        """,
        (employee_id, days, request_id, note, created_by),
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


def has_cancellation_reversal(request_id: UUID) -> bool:
    row = fetch_one(
        """
        SELECT 1 AS exists
        FROM leave_entries
        WHERE request_id = %s
          AND kind = 'correction'
          AND days > 0
        LIMIT 1
        """,
        (request_id,),
    )
    return row is not None

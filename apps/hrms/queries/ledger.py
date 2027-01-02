"""Parameterized SQL queries for the append-only leave ledger."""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from apps.common.db.queries import fetch_all, fetch_one


def get_employee_balance(
    employee_id: UUID, *, leave_type_id: UUID | None = None, before_utc: datetime | None = None,
) -> Decimal:
    """The balance of one type of leave. Without a type it is ordinary leave."""
    if before_utc is None:
        row = fetch_one(
            """
            SELECT COALESCE(SUM(days), 0)::numeric(7, 2) AS balance
            FROM leave_entries
            WHERE employee_id = %s
              AND leave_type_id IS NOT DISTINCT FROM %s
            """,
            (employee_id, leave_type_id),
        )
    else:
        row = fetch_one(
            """
            SELECT COALESCE(SUM(days), 0)::numeric(7, 2) AS balance
            FROM leave_entries
            WHERE employee_id = %s
              AND leave_type_id IS NOT DISTINCT FROM %s
              AND created_at < %s
            """,
            (employee_id, leave_type_id, before_utc),
        )
    return Decimal(row["balance"]) if row else Decimal("0.00")


def get_employee_pending_days(employee_id: UUID, *, leave_type_id: UUID | None = None) -> Decimal:
    """The days that waiting requests will take from the balance, so without unpaid days."""
    row = fetch_one(
        """
        SELECT COALESCE(SUM(days - unpaid_days), 0)::numeric(7, 2) AS pending_days
        FROM leave_requests
        WHERE employee_id = %s
          AND status = 'pending'
          AND leave_type = 'leave'
          AND leave_type_id IS NOT DISTINCT FROM %s
        """,
        (employee_id, leave_type_id),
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
            lt.name AS leave_type_name,
            le.period,
            le.request_id,
            le.note,
            le.created_by,
            le.created_at
        FROM leave_entries AS le
        LEFT JOIN leave_types AS lt ON lt.id = le.leave_type_id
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
        SELECT employee_id, leave_type_id, kind, reversal_of IS NOT NULL AS is_refund, SUM(days) AS days
        FROM leave_entries
        WHERE employee_id = ANY(%s)
        GROUP BY employee_id, leave_type_id, kind, reversal_of IS NOT NULL
        """,
        (employee_ids,),
    )


def list_leave_days() -> dict[tuple[UUID, UUID | None], dict]:
    """Waiting and unpaid days by employee and type, for everyone whose balance the viewer may see. Needs rls_context."""
    return {(row["employee_id"], row["leave_type_id"]): row for row in fetch_all(
        "SELECT employee_id, leave_type_id, pending_days, pending_unpaid, unpaid_days FROM app_leave_days()")}


def is_period_credited(period: str, *, leave_type_id: UUID | None) -> bool:
    return fetch_one(
        "SELECT 1 AS yes FROM leave_entries WHERE kind = 'quarter_credit' AND period = %s"
        " AND leave_type_id IS NOT DISTINCT FROM %s LIMIT 1", (period, leave_type_id)) is not None


def insert_credit_if_absent(
    *,
    employee_id: UUID,
    days: Decimal,
    period: str,
    overlapping: list[str],
    note: str,
    created_by: UUID,
    leave_type_id: UUID | None = None,
) -> dict | None:
    """Credit one period, unless a credit already covers part of it. The caller has locked the employee."""
    return fetch_one(
        """
        INSERT INTO leave_entries (employee_id, leave_type_id, days, kind, period, note, created_by)
        SELECT %s, %s, %s, 'quarter_credit', %s, %s, %s
        WHERE NOT EXISTS (
            SELECT 1 FROM leave_entries WHERE employee_id = %s AND kind = 'quarter_credit' AND period = ANY(%s)
                AND leave_type_id IS NOT DISTINCT FROM %s
        )
        ON CONFLICT DO NOTHING
        RETURNING id, employee_id, days, kind, period, created_at
        """,
        (employee_id, leave_type_id, days, period, note, created_by, employee_id, overlapping, leave_type_id),
    )


def insert_year_end_expiry_if_absent(
    *,
    employee_id: UUID,
    days: Decimal,
    period: str,
    note: str,
    created_by: UUID,
    leave_type_id: UUID | None = None,
) -> dict | None:
    return fetch_one(
        """
        INSERT INTO leave_entries (employee_id, leave_type_id, days, kind, period, note, created_by)
        VALUES (%s, %s, %s, 'year_end_expiry', %s, %s, %s)
        ON CONFLICT DO NOTHING
        RETURNING id, employee_id, days, kind, period, created_at
        """,
        (employee_id, leave_type_id, days, period, note, created_by),
    )


# The notes of the corrections that settle_credits makes, each followed by the period. They are how it finds them again.
LEAVING_NOTE = "Last working day: "
NOT_COVERED_NOTE = "Not covered by the leave policy: "


def list_credits_to_settle(not_covered: list[str]) -> list[dict]:
    """The ordinary leave credits that may no longer fit: of people with a last working day or outside the policy, and
    those that were corrected for one of the two before."""
    return fetch_all(
        """
        SELECT * FROM (
            SELECT c.employee_id, c.period, c.days AS credited, e.joined_on, e.left_on, e.leave_group,
                COALESCE((SELECT SUM(a.days) FROM leave_entries AS a WHERE a.employee_id = c.employee_id
                    AND a.kind = 'correction' AND a.leave_type_id IS NULL AND a.note = %s || c.period), 0) AS leaving,
                COALESCE((SELECT SUM(a.days) FROM leave_entries AS a WHERE a.employee_id = c.employee_id
                    AND a.kind = 'correction' AND a.leave_type_id IS NULL AND a.note = %s || c.period), 0) AS uncovered
            FROM leave_entries AS c JOIN employees AS e ON e.id = c.employee_id
            WHERE c.kind = 'quarter_credit' AND c.leave_type_id IS NULL
        ) AS credits
        WHERE left_on IS NOT NULL OR leaving <> 0 OR uncovered <> 0 OR leave_group = ANY(%s)
        ORDER BY employee_id, period
        """,
        (LEAVING_NOTE, NOT_COVERED_NOTE, not_covered),
    )


def insert_correction_entry(
    *,
    employee_id: UUID,
    days: Decimal,
    note: str,
    created_by: UUID,
    request_id: UUID | None = None,
    reversal_of: UUID | None = None,
    leave_type_id: UUID | None = None,
) -> dict:
    row = fetch_one(
        """
        INSERT INTO leave_entries (employee_id, leave_type_id, days, kind, period, request_id, note, created_by, reversal_of)
        VALUES (%s, %s, %s, 'correction', NULL, %s, %s, %s, %s)
        RETURNING id, employee_id, days, kind, period, request_id, note, created_by, created_at
        """,
        (employee_id, leave_type_id, days, request_id, note, created_by, reversal_of),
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
    leave_type_id: UUID | None = None,
) -> dict | None:
    """Insert negative leave_taken debit idempotently per request_id."""
    return fetch_one(
        """
        INSERT INTO leave_entries (employee_id, leave_type_id, days, kind, period, request_id, note, created_by)
        VALUES (%s, %s, %s, 'leave_taken', NULL, %s, %s, %s)
        ON CONFLICT (request_id) WHERE kind = 'leave_taken' AND request_id IS NOT NULL DO NOTHING
        RETURNING id, employee_id, days, kind, period, request_id, note, created_by, created_at
        """,
        (employee_id, leave_type_id, days, request_id, note, created_by),
    )

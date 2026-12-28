"""Parameterized SQL queries for shared holidays."""

from datetime import date
from uuid import UUID

from apps.common.db.queries import fetch_all, fetch_one


def list_holidays(*, year: int | None = None, from_day: date | None = None, to_day: date | None = None) -> list[dict]:
    clauses: list[str] = []
    params: list[object] = []

    if year is not None:
        clauses.append("day >= %s AND day <= %s")
        params.extend((date(year, 1, 1), date(year, 12, 31)))
    if from_day is not None:
        clauses.append("day >= %s")
        params.append(from_day)
    if to_day is not None:
        clauses.append("day <= %s")
        params.append(to_day)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return fetch_all(
        f"""
        SELECT id, day, name
        FROM holidays
        {where_sql}
        ORDER BY day ASC
        """,
        params,
    )


def get_holiday_by_id(holiday_id: UUID) -> dict | None:
    return fetch_one(
        """
        SELECT id, day, name
        FROM holidays
        WHERE id = %s
        """,
        (holiday_id,),
    )


def get_holiday_by_day(day: date) -> dict | None:
    return fetch_one(
        """
        SELECT id, day, name
        FROM holidays
        WHERE day = %s
        """,
        (day,),
    )


def insert_holiday(*, day: date, name: str) -> dict:
    row = fetch_one(
        """
        INSERT INTO holidays (day, name)
        VALUES (%s, %s)
        ON CONFLICT (day) DO NOTHING
        RETURNING id, day, name
        """,
        (day, name),
    )
    if row is None:
        raise ValueError("Holiday already exists on that date")
    return row


def update_holiday(*, holiday_id: UUID, day: date, name: str) -> dict | None:
    return fetch_one(
        """
        UPDATE holidays
        SET day = %s, name = %s
        WHERE id = %s
        RETURNING id, day, name
        """,
        (day, name, holiday_id),
    )


def delete_holiday(holiday_id: UUID) -> dict | None:
    return fetch_one(
        """
        DELETE FROM holidays
        WHERE id = %s
        RETURNING id, day, name
        """,
        (holiday_id,),
    )

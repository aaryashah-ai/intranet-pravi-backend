"""Small helpers for parameterized raw SQL using Django's configured connections."""

from collections.abc import Sequence
from typing import Any

from django.db import connections


def fetch_all(sql: str, params: Sequence[Any] = (), *, using: str = "default") -> list[dict[str, Any]]:
    with connections[using].cursor() as cursor:
        cursor.execute(sql, params)
        if cursor.description is None:
            raise ValueError("fetch_all() requires a statement that returns rows")
        columns = [column[0] for column in cursor.description]
        return [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]


def fetch_one(sql: str, params: Sequence[Any] = (), *, using: str = "default") -> dict[str, Any] | None:
    with connections[using].cursor() as cursor:
        cursor.execute(sql, params)
        if cursor.description is None:
            raise ValueError("fetch_one() requires a statement that returns rows")
        row = cursor.fetchone()
        if row is None:
            return None
        columns = [column[0] for column in cursor.description]
        return dict(zip(columns, row, strict=True))


def execute(sql: str, params: Sequence[Any] = (), *, using: str = "default") -> int:
    """Execute one parameterized INSERT/UPDATE/DELETE and return its affected-row count."""
    with connections[using].cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.rowcount

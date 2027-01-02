"""Birthday, wedding anniversary and the leave types that a super admin added. Column names below are fixed by this file."""

from uuid import UUID

from apps.common.db.queries import execute, fetch_all, fetch_one

FIELDS = ("name", "leave_days", "leave_every", "leave_credit_day", "leave_next_days", "leave_next_every", "leave_next_from",
          "leave_carry_limit", "is_active", "on_date", "starts_on", "year_limit")
COLUMNS = f"id, {', '.join(FIELDS)}, special, per_occasion, standard"


def list_types(*, removed: bool = False) -> list[dict]:
    """The types in use, by name. removed adds those that were taken out of use."""
    return fetch_all(f"SELECT {COLUMNS} FROM leave_types WHERE is_active OR %s ORDER BY lower(name), id", (removed,))


def list_special(*, active: bool = True) -> list[dict]:
    """Birthday and wedding anniversary: those in use, or those that were removed."""
    return fetch_all(f"SELECT {COLUMNS} FROM leave_types WHERE special IS NOT NULL AND is_active = %s ORDER BY name", (active,))


def list_removed_standard() -> list[dict]:
    """The types of the leave policy that were removed and can come back."""
    return fetch_all(f"SELECT {COLUMNS} FROM leave_types WHERE (special IS NOT NULL OR per_occasion) AND NOT is_active ORDER BY name")


def get_type(type_id: UUID, *, lock: bool = False) -> dict | None:
    return fetch_one(f"SELECT {COLUMNS} FROM leave_types WHERE id = %s{' FOR UPDATE' if lock else ''}", (type_id,))


def is_per_occasion(type_id: UUID | None) -> bool:
    return type_id is not None and get_type(type_id)["per_occasion"]


def name_in_use(name: str, *, except_id: UUID | None = None) -> bool:
    return fetch_one("SELECT 1 AS yes FROM leave_types WHERE is_active AND lower(name) = lower(%s) AND id IS DISTINCT FROM %s",
                     (name, except_id)) is not None


def insert_type(*, name, leave_days, leave_every, leave_credit_day, leave_carry_limit, starts_on, created_by) -> dict:
    return fetch_one(
        f"""
        INSERT INTO leave_types (name, leave_days, leave_every, leave_credit_day, leave_carry_limit, starts_on, created_by)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        RETURNING {COLUMNS}
        """,
        (name, leave_days, leave_every, leave_credit_day, leave_carry_limit, starts_on, created_by),
    )


def save_type(type_id: UUID, values: dict) -> None:
    execute(f"UPDATE leave_types SET {', '.join(f'{field} = %s' for field in FIELDS)} WHERE id = %s",
            (*(values[field] for field in FIELDS), type_id))

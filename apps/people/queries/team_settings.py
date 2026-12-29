"""Company settings and the values teams replace. Column names below are fixed by this file."""

from apps.common.db.queries import execute, fetch_one

FIELDS = ("member_leave_view", "manager_leave_scope", "leave_days_per_quarter", "leave_carry_limit",
          "escalate_after_days")
COLUMNS = ", ".join(FIELDS)


def get_company():
    return fetch_one(f"SELECT id, {COLUMNS} FROM settings WHERE singleton")


def get_team(team_id):
    row = fetch_one(f"SELECT {COLUMNS} FROM team_settings WHERE team_id = %s", (team_id,))
    return row or dict.fromkeys(FIELDS)


def save_company(values, updated_by):
    execute("UPDATE settings SET " + ", ".join(f"{field} = %s" for field in FIELDS)
            + ", updated_by = %s, updated_at = now() WHERE singleton",
            (*(values[field] for field in FIELDS), updated_by))


def save_team(team_id, values, updated_by):
    execute(f"INSERT INTO team_settings (team_id, {COLUMNS}, updated_by) VALUES (%s, %s, %s, %s, %s, %s, %s)"
            " ON CONFLICT (team_id) DO UPDATE SET "
            + ", ".join(f"{field} = excluded.{field}" for field in (*FIELDS, "updated_by")) + ", updated_at = now()",
            (team_id, *(values[field] for field in FIELDS), updated_by))

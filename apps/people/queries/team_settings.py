"""Company settings and the values teams replace. Column names below are fixed by this file."""

from apps.common.db.queries import execute, fetch_all, fetch_one

FIELDS = ("member_leave_view", "manager_leave_scope", "leave_days", "leave_carry_limit",
          "escalate_after_days")
COLUMNS = ", ".join(FIELDS)
# How often days are given is the same for every team. leave_next_* is a new schedule that has not started yet.
COMPANY_FIELDS = (*FIELDS, "leave_every", "leave_credit_day", "leave_next_days", "leave_next_every", "leave_next_from",
                  "leave_is_active", "saturdays_off")


def get_company():
    return fetch_one(f"SELECT id, {', '.join(COMPANY_FIELDS)} FROM settings WHERE singleton")


def get_saturdays_off():
    """The Saturdays of each month that are a weekly off."""
    return fetch_one("SELECT saturdays_off FROM settings WHERE singleton")["saturdays_off"]


def get_team(team_id):
    row = fetch_one(f"SELECT {COLUMNS} FROM team_settings WHERE team_id = %s", (team_id,))
    return row or dict.fromkeys(FIELDS)


def list_teams_with_own_days():
    return [row["name"] for row in fetch_all(
        "SELECT t.name FROM team_settings AS ts JOIN teams AS t ON t.id = ts.team_id"
        " WHERE ts.leave_days IS NOT NULL ORDER BY t.name")]


def save_company(values, updated_by):
    execute("UPDATE settings SET " + ", ".join(f"{field} = %s" for field in COMPANY_FIELDS)
            + ", updated_by = %s, updated_at = now() WHERE singleton",
            (*(values[field] for field in COMPANY_FIELDS), updated_by))


def save_team(team_id, values, updated_by):
    execute(f"INSERT INTO team_settings (team_id, {COLUMNS}, updated_by) VALUES (%s, %s, %s, %s, %s, %s, %s)"
            " ON CONFLICT (team_id) DO UPDATE SET "
            + ", ".join(f"{field} = excluded.{field}" for field in (*FIELDS, "updated_by")) + ", updated_at = now()",
            (team_id, *(values[field] for field in FIELDS), updated_by))

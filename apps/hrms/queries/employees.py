"""Parameterized SQL queries for employee lookups without leaking PII."""

from datetime import date
from uuid import UUID

from apps.common.db.queries import fetch_all, fetch_one
from apps.hrms.queries.settings import TEAM_LEAVE_JOINS, TEAM_LEAVE_NUMBERS


def get_employee_by_user_id(user_id: UUID) -> dict | None:
    return fetch_one(
        """
        SELECT
            e.id,
            e.user_id,
            u.name,
            e.job_title,
            e.team_id,
            e.manager_id,
            e.joined_on,
            e.left_on,
            u.is_active
        FROM employees AS e
        JOIN users AS u ON u.id = e.user_id
        WHERE e.user_id = %s
        """,
        (user_id,),
    )


def get_leave_group(employee_id: UUID) -> str:
    """Whether the leave policy covers them, see leave_rules."""
    return fetch_one("SELECT leave_group FROM employees WHERE id = %s", (employee_id,))["leave_group"]


def get_employee_for_update(employee_id: UUID) -> dict | None:
    """Lock the employee row so concurrent balance/credit operations serialize per employee."""
    return fetch_one(
        """
        SELECT
            e.id,
            e.user_id,
            e.manager_id,
            e.team_id,
            e.joined_on,
            e.left_on,
            u.is_active
        FROM employees AS e
        JOIN users AS u ON u.id = e.user_id
        WHERE e.id = %s
        FOR UPDATE OF e
        """,
        (employee_id,),
    )


def list_eligible_employees_for_period(period_start: date, period_end: date) -> list[dict]:
    """Return active employees eligible during [period_start, period_end] with their team's leave numbers, in a fixed order."""
    return fetch_all(
        f"""
        SELECT
            e.id,
            e.user_id,
            e.joined_on,
            e.left_on,
            e.leave_group,
            {TEAM_LEAVE_NUMBERS}
        FROM employees AS e
        JOIN users AS u ON u.id = e.user_id
        {TEAM_LEAVE_JOINS}
        WHERE u.is_active = TRUE
          AND e.joined_on <= %s
          AND (e.left_on IS NULL OR e.left_on >= %s)
        ORDER BY e.id
        """,
        (period_end, period_start),
    )


def list_current_employees(today: date, *, joining_later: bool = False) -> list[dict]:
    """Everyone who works here now, by name. With joining_later also those whose first day is still ahead."""
    return fetch_all(
        """
        SELECT e.id AS employee_id, u.name AS employee_name, e.job_title, e.team_id, t.name AS team_name
        FROM employees AS e
        JOIN users AS u ON u.id = e.user_id
        LEFT JOIN teams AS t ON t.id = e.team_id
        WHERE u.is_active AND (e.joined_on <= %s OR %s) AND (e.left_on IS NULL OR e.left_on >= %s)
        ORDER BY lower(u.name), e.id
        """,
        (today, joining_later, today),
    )


def get_employee_summary_by_id(employee_id: UUID) -> dict | None:
    return fetch_one(
        """
        SELECT
            e.id,
            e.user_id,
            u.name,
            e.job_title,
            e.team_id,
            e.manager_id,
            e.joined_on,
            e.left_on,
            u.is_active
        FROM employees AS e
        JOIN users AS u ON u.id = e.user_id
        WHERE e.id = %s
        """,
        (employee_id,),
    )


def find_other_super_admin(employee_id: UUID) -> dict | None:
    """Who decides for a super admin: another one. None for everyone else, and for the only super admin."""
    return fetch_one(
        """
        SELECT other.id
        FROM employees AS e
        JOIN users AS u ON u.id = e.user_id AND u.role = 'super_admin'
        JOIN users AS other_user ON other_user.role = 'super_admin' AND other_user.is_active AND other_user.id <> u.id
        JOIN employees AS other ON other.user_id = other_user.id AND other.left_on IS NULL
        WHERE e.id = %s
        ORDER BY other_user.created_at, other.id
        LIMIT 1
        """,
        (employee_id,),
    )


def get_department_head_for_employee(employee_id: UUID) -> dict | None:
    """The head of the department of the employee's team. Nobody below a super admin decides for them because of this."""
    return fetch_one(
        """
        SELECT
            head.id,
            head.user_id,
            u.is_active,
            head.left_on
        FROM employees AS emp
        JOIN teams AS t ON t.id = emp.team_id
        JOIN departments AS d ON d.id = t.department_id
        JOIN users AS emp_user ON emp_user.id = emp.user_id AND emp_user.role <> 'super_admin'
        JOIN employees AS head ON head.id = d.head_id
        JOIN users AS u ON u.id = head.user_id
        WHERE emp.id = %s
          AND d.is_active = TRUE
          AND t.is_active = TRUE
          AND head.id <> emp.id
          AND u.is_active = TRUE
        """,
        (employee_id,),
    )


def find_fallback_leave_manager(exclude_employee_id: UUID) -> dict | None:
    """Return first active employee holding leave.approve other than exclude_employee_id."""
    return fetch_one(
        """
        SELECT
            e.id,
            e.user_id
        FROM employees AS e
        JOIN users AS u ON u.id = e.user_id
        JOIN user_permissions AS up ON up.user_id = u.id
        JOIN permissions AS p ON p.id = up.permission_id
        WHERE p.key = 'leave_approvals.update'
          AND u.is_active = TRUE
          AND e.left_on IS NULL
          AND e.id <> %s
        ORDER BY e.id ASC
        LIMIT 1
        """,
        (exclude_employee_id,),
    )


def has_regular_approver(employee_id: UUID) -> bool:
    """Whether a manager, department head or other super admin decides this person's leave, rather than any leave manager."""
    row = fetch_one("SELECT manager_id FROM employees WHERE id = %s", (employee_id,))
    return row["manager_id"] is not None or find_other_super_admin(employee_id) is not None \
        or get_department_head_for_employee(employee_id) is not None


def is_active_leave_manager(employee_id: UUID) -> bool:
    return fetch_one(
        """
        SELECT e.id
        FROM employees AS e
        JOIN users AS u ON u.id = e.user_id
        JOIN user_permissions AS up ON up.user_id = u.id
        JOIN permissions AS p ON p.id = up.permission_id
        WHERE e.id = %s
          AND p.key = 'leave_approvals.update'
          AND u.is_active = TRUE
          AND e.left_on IS NULL
        """,
        (employee_id,),
    ) is not None


def is_manager_of(manager_employee_id: UUID, employee_id: UUID) -> bool:
    """The employee's own manager, or the manager of their team."""
    return fetch_one(
        """
        SELECT 1 AS yes
        FROM employees AS e
        LEFT JOIN teams AS t ON t.id = e.team_id
        WHERE e.id = %s
          AND %s IN (e.manager_id, t.manager_id)
        """,
        (employee_id, manager_employee_id),
    ) is not None


def is_manager_away_on_date(manager_employee_id: UUID, check_day: date) -> bool:
    """Return True if manager is inactive/departed or on approved leave for all of check_day."""
    row = fetch_one(
        """
        SELECT
            u.is_active,
            e.left_on,
            app_on_approved_leave(e.id, %s) AS on_leave
        FROM employees AS e
        JOIN users AS u ON u.id = e.user_id
        WHERE e.id = %s
        """,
        (check_day, manager_employee_id),
    )
    if row is None:
        return True
    if not row["is_active"]:
        return True
    if row["left_on"] is not None and row["left_on"] < check_day:
        return True
    return bool(row["on_leave"])


def list_active_employees_by_ids(employee_ids: list[UUID]) -> list[dict]:
    if not employee_ids:
        return []
    return fetch_all(
        """
        SELECT e.id, e.user_id
        FROM employees AS e
        JOIN users AS u ON u.id = e.user_id
        WHERE e.id = ANY(%s)
          AND u.is_active = TRUE
          AND e.left_on IS NULL
        """,
        (employee_ids,),
    )

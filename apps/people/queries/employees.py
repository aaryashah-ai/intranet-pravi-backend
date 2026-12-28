"""Employee reads keep ownership limits in SQL and separate work from personal fields."""

from apps.common.db.queries import execute, fetch_all, fetch_one

WORK_COLUMNS = """e.id, e.user_id, u.name, e.job_title, e.team_id, t.name AS team_name,
    t.department_id, d.name AS department_name, e.manager_id, e.meeting_provider"""
PRIVATE_COLUMNS = """e.joined_on, e.left_on, e.application_id, e.phone, e.personal_email,
    e.date_of_birth, e.address, e.emergency_contact_name, e.emergency_contact_phone"""
JOINS = """FROM employees e JOIN users u ON u.id = e.user_id
    LEFT JOIN teams t ON t.id = e.team_id LEFT JOIN departments d ON d.id = t.department_id """
PROFILE_FIELDS = ("job_title", "team_id", "manager_id", "meeting_provider", "joined_on", "left_on",
                  "phone", "personal_email", "date_of_birth", "address", "emergency_contact_name",
                  "emergency_contact_phone")


def get_profile(*, actor_id, can_manage, super_admin, employee_id=None, own=False):
    return fetch_one("SELECT " + WORK_COLUMNS + ", " + PRIVATE_COLUMNS + ", u.role " + JOINS + """
        WHERE (%s::uuid IS NULL OR e.id = %s) AND (NOT %s OR e.user_id = %s)
        AND (e.user_id = %s OR (%s AND (%s OR u.role NOT IN ('admin', 'super_admin'))))""",
        (employee_id, employee_id, own, actor_id, actor_id, can_manage, super_admin))


def profile_page(*, super_admin, actor_id, limit, offset):
    where = "WHERE (%s OR u.role NOT IN ('admin', 'super_admin') OR u.id = %s)"
    params = (super_admin, actor_id)
    total = fetch_one("SELECT COUNT(*) AS total " + JOINS + where, params)["total"]
    items = fetch_all("SELECT " + WORK_COLUMNS + ", " + PRIVATE_COLUMNS + ", u.role " + JOINS + where
                      + " ORDER BY lower(u.name), e.id LIMIT %s OFFSET %s", (*params, limit, offset))
    return {"items": items, "total": total, "limit": limit, "offset": offset}


def get_record(employee_id):
    return fetch_one("SELECT e.*, u.role, u.is_active AS user_active " + JOINS + "WHERE e.id = %s", (employee_id,))


def get_by_user(user_id):
    return fetch_one("SELECT id FROM employees WHERE user_id = %s", (user_id,))


def active_employee(employee_id, today):
    return fetch_one("""SELECT e.id FROM employees e JOIN users u ON u.id = e.user_id
        WHERE e.id = %s AND u.is_active AND e.joined_on <= %s AND (e.left_on IS NULL OR e.left_on >= %s)""",
        (employee_id, today, today))


def directory_page(*, permission, today, limit, offset):
    where = """WHERE u.is_active AND e.joined_on <= %s AND (e.left_on IS NULL OR e.left_on >= %s)
        AND (%s::text IS NULL OR EXISTS (SELECT 1 FROM user_permissions up
        JOIN permissions p ON p.id = up.permission_id WHERE up.user_id = u.id AND p.key = %s))"""
    params = (today, today, permission, permission)
    total = fetch_one("SELECT COUNT(*) AS total " + JOINS + where, params)["total"]
    items = fetch_all("SELECT " + WORK_COLUMNS + " " + JOINS + where
                      + " ORDER BY lower(u.name), e.id LIMIT %s OFFSET %s", (*params, limit, offset))
    return {"items": items, "total": total, "limit": limit, "offset": offset}


def direct_reports(user_id, today):
    return fetch_all("SELECT " + WORK_COLUMNS + " " + JOINS + """
        WHERE e.manager_id = (SELECT id FROM employees WHERE user_id = %s)
        AND u.is_active AND e.joined_on <= %s AND (e.left_on IS NULL OR e.left_on >= %s)
        ORDER BY lower(u.name), e.id""", (user_id, today, today))


def reporting_tree():
    return fetch_all("SELECT " + WORK_COLUMNS + " " + JOINS + " ORDER BY lower(u.name), e.id")


def reporting_chain(employee_id):
    return fetch_all("""WITH RECURSIVE chain AS (
        SELECT id, manager_id FROM employees WHERE id = %s
        UNION SELECT e.id, e.manager_id FROM employees e JOIN chain c ON e.id = c.manager_id
    ) SELECT id FROM chain""", (employee_id,))


def create(user_id, values):
    return fetch_one("INSERT INTO employees (user_id, " + ", ".join(PROFILE_FIELDS) + ") VALUES ("
                     + ", ".join(["%s"] * (len(PROFILE_FIELDS) + 1)) + ") RETURNING id",
                     (user_id, *(values.get(field) for field in PROFILE_FIELDS)))["id"]


def update(employee_id, values):
    # Column identifiers are a fixed server-side tuple, never request-provided keys.
    execute("UPDATE employees SET " + ", ".join(field + " = %s" for field in PROFILE_FIELDS)
            + " WHERE id = %s", (*(values[field] for field in PROFILE_FIELDS), employee_id))

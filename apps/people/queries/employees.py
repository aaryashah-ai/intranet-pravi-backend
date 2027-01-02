"""Employee reads keep ownership limits in SQL and separate work from personal fields."""

from dataclasses import replace
from uuid import uuid4

from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.security.fields import EMPLOYEES

WORK_COLUMNS = """e.id, e.user_id, u.name, e.job_title, e.team_id, t.name AS team_name,
    t.department_id, d.name AS department_name, e.manager_id, e.meeting_provider"""
PRIVATE_COLUMNS = """e.joined_on, e.left_on, e.application_id, e.phone, e.personal_email,
    e.date_of_birth, e.address, e.emergency_contact_name, e.emergency_contact_relation, e.emergency_contact_phone, e.blood_group,
    e.wedding_date, e.leave_group, """ + ", ".join(
    "e." + column for column in EMPLOYEES.stored)
JOINS = """FROM employees e JOIN users u ON u.id = e.user_id
    LEFT JOIN teams t ON t.id = e.team_id LEFT JOIN departments d ON d.id = t.department_id """
# Only the two dates that come back every year.
YEARLY_DATES = replace(EMPLOYEES, columns={key: EMPLOYEES.columns[key] for key in ("date_of_birth", "wedding_date")},
                       indexes={})
# What people may change on their own record.
PERSONAL_FIELDS = ("phone", "personal_email", "date_of_birth", "address", "emergency_contact_name",
                   "emergency_contact_relation", "emergency_contact_phone", "blood_group", "wedding_date")
PROFILE_FIELDS = ("job_title", "team_id", "manager_id", "meeting_provider", "joined_on", "left_on", "leave_group",
                  *PERSONAL_FIELDS)
WRITE_COLUMNS = (*PROFILE_FIELDS, *EMPLOYEES.stored)


def write_values(employee_id, values):
    # Personal fields are stored encrypted; their original plain columns are always cleared.
    plain = {field: None if field in EMPLOYEES.columns else values.get(field) for field in PROFILE_FIELDS}
    sealed = EMPLOYEES.seal(employee_id, values)
    plain["leave_group"] = values.get("leave_group") or "consultant"
    return tuple({**plain, **sealed}[column] for column in WRITE_COLUMNS)


def get_profile(*, actor_id, can_manage, super_admin, employee_id=None, own=False):
    return EMPLOYEES.open(fetch_one("SELECT " + WORK_COLUMNS + ", " + PRIVATE_COLUMNS + ", u.role " + JOINS + """
        WHERE (%s::uuid IS NULL OR e.id = %s) AND (NOT %s OR e.user_id = %s)
        AND (e.user_id = %s OR (%s AND (%s OR u.role NOT IN ('admin', 'super_admin'))))""",
        (employee_id, employee_id, own, actor_id, actor_id, can_manage, super_admin)))


def profile_page(*, super_admin, actor_id, limit, offset):
    where = "WHERE (%s OR u.role NOT IN ('admin', 'super_admin') OR u.id = %s)"
    params = (super_admin, actor_id)
    total = fetch_one("SELECT COUNT(*) AS total " + JOINS + where, params)["total"]
    items = fetch_all("SELECT " + WORK_COLUMNS + ", " + PRIVATE_COLUMNS + ", u.role " + JOINS + where
                      + " ORDER BY lower(u.name), e.id LIMIT %s OFFSET %s", (*params, limit, offset))
    return {"items": [EMPLOYEES.open(item) for item in items], "total": total, "limit": limit, "offset": offset}


def get_record(employee_id):
    return EMPLOYEES.open(fetch_one("SELECT e.*, u.role, u.is_active AS user_active " + JOINS + "WHERE e.id = %s", (employee_id,)))


def list_yearly_dates(employee_ids):
    """Birth and wedding dates of these people. The other personal fields stay closed."""
    return [YEARLY_DATES.open(row) for row in fetch_all(
        "SELECT id, date_of_birth, wedding_date, " + ", ".join(YEARLY_DATES.stored) + " FROM employees WHERE id = ANY(%s)",
        (employee_ids,))]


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


def colleagues(today):
    """Work details that any signed-in person may see about current staff."""
    return fetch_all("SELECT " + WORK_COLUMNS + """,
        CASE WHEN u.role = 'hr' THEN 'hr' WHEN u.role IN ('admin', 'super_admin') THEN 'admin'
            WHEN EXISTS (SELECT 1 FROM employees r JOIN users ru ON ru.id = r.user_id WHERE r.manager_id = e.id
                AND ru.is_active AND (r.left_on IS NULL OR r.left_on >= %s)) THEN 'manager'
            ELSE 'employee' END AS "group",
        EXISTS (SELECT 1 FROM teams mt WHERE mt.manager_id = e.id) AS leads_team """ + JOINS + """
        WHERE u.is_active AND e.joined_on <= %s AND (e.left_on IS NULL OR e.left_on >= %s) ORDER BY lower(u.name), e.id""",
        (today, today, today))


def get_role(employee_id):
    return fetch_one("SELECT u.role FROM employees e JOIN users u ON u.id = e.user_id WHERE e.id = %s", (employee_id,))["role"]


TREE_COLUMNS = """e.id, e.user_id, u.name, u.role, e.job_title, e.team_id, e.manager_id, mu.name AS manager_name"""
TREE_JOINS = """FROM employees e JOIN users u ON u.id = e.user_id
    LEFT JOIN employees m ON m.id = e.manager_id LEFT JOIN users mu ON mu.id = m.user_id """
CURRENT = "u.is_active AND (e.left_on IS NULL OR e.left_on >= %s)"


def team_people(team_id, manager_id, today):
    """Current staff of a team, and its manager, who can be in another team."""
    return fetch_all(f"SELECT {TREE_COLUMNS} {TREE_JOINS} WHERE (e.team_id = %s OR e.id = %s) AND {CURRENT}"
                     " ORDER BY lower(u.name), e.id", (team_id, manager_id, today))


def first_super_admin(today):
    """Someone with an employee record if possible. Without one, id is the account's and nobody can report to them."""
    return fetch_one(f"""SELECT COALESCE(e.id, u.id) AS id, u.id AS user_id, u.name, u.role,
            COALESCE(e.job_title, 'Super admin') AS job_title, e.team_id, e.manager_id, NULL AS manager_name,
            e.id IS NOT NULL AS has_record
        FROM users u LEFT JOIN employees e ON e.user_id = u.id WHERE u.role = 'super_admin' AND {CURRENT}
        ORDER BY e.id IS NULL, u.created_at, u.id LIMIT 1""", (today,))


def reporting_chain_people(employee_id):
    """This person and everyone above them, the nearest first."""
    return fetch_all(f"""WITH RECURSIVE chain AS (
            SELECT id, manager_id, 0 AS step, ARRAY[id] AS seen FROM employees WHERE id = %s
            UNION ALL
            SELECT e.id, e.manager_id, c.step + 1, c.seen || e.id FROM employees e
            JOIN chain c ON e.id = c.manager_id WHERE NOT e.id = ANY(c.seen))
        SELECT {TREE_COLUMNS}, u.is_active AND (e.left_on IS NULL OR e.left_on >= CURRENT_DATE) AS is_current
        FROM chain JOIN employees e ON e.id = chain.id {TREE_JOINS[len("FROM employees e "):]}
        ORDER BY chain.step""", (employee_id,))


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


def lock_joined(application_id):
    return fetch_one("""SELECT joined_at, EXISTS (SELECT 1 FROM onboardings o WHERE o.application_id = applications.id
        AND o.status <> 'stopped' AND o.verified_at IS NOT NULL) AS is_verified FROM applications WHERE id = %s FOR UPDATE""", (application_id,))


def of_application(application_id):
    return fetch_one("SELECT id FROM employees WHERE application_id=%s", (application_id,))


def create(user_id, values, application_id=None):
    # The ID is part of the encryption context, so it must exist before the insert.
    employee_id = uuid4()
    execute("INSERT INTO employees (id, user_id, application_id, " + ", ".join(WRITE_COLUMNS) + ") VALUES ("
            + ", ".join(["%s"] * (len(WRITE_COLUMNS) + 3)) + ")",
            (employee_id, user_id, application_id, *write_values(employee_id, values)))
    return employee_id


def update(employee_id, values):
    # Column identifiers are a fixed server-side tuple, never request-provided keys.
    execute("UPDATE employees SET " + ", ".join(field + " = %s" for field in WRITE_COLUMNS)
            + " WHERE id = %s", (*write_values(employee_id, values), employee_id))

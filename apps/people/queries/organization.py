"""Parameterized organization SQL. Identifiers below are fixed by application code."""

from apps.common.db.queries import execute, fetch_all, fetch_one


def get_department(department_id):
    return fetch_one("SELECT id, name, head_id, is_active FROM departments WHERE id = %s", (department_id,))


def get_team(team_id):
    return fetch_one("SELECT id, name, department_id, manager_id, parent_team_id, is_active FROM teams WHERE id = %s", (team_id,))


def department_page(*, active, limit, offset):
    where = "WHERE (%s::boolean IS NULL OR is_active = %s)"
    params = (active, active)
    total = fetch_one("SELECT COUNT(*) AS total FROM departments " + where, params)["total"]
    rows = fetch_all("SELECT id, name, head_id, is_active FROM departments " + where
                     + " ORDER BY lower(name), id LIMIT %s OFFSET %s", (*params, limit, offset))
    return {"items": rows, "total": total, "limit": limit, "offset": offset}


def team_page(*, department_id, active, limit, offset):
    where = """WHERE (%s::uuid IS NULL OR t.department_id = %s)
        AND (%s::boolean IS NULL OR (t.is_active AND d.is_active) = %s)"""
    params = (department_id, department_id, active, active)
    total = fetch_one("SELECT COUNT(*) AS total FROM teams t JOIN departments d ON d.id = t.department_id " + where, params)["total"]
    rows = fetch_all(
        """SELECT t.id, t.name, t.department_id, t.manager_id, t.parent_team_id, t.is_active,
        (t.is_active AND d.is_active) AS selectable
        FROM teams t JOIN departments d ON d.id = t.department_id """ + where
        + " ORDER BY lower(t.name), t.id LIMIT %s OFFSET %s", (*params, limit, offset),
    )
    return {"items": rows, "total": total, "limit": limit, "offset": offset}


def create_department(values):
    return fetch_one(
        "INSERT INTO departments (name, head_id) VALUES (%s, %s) RETURNING id",
        (values["name"], values.get("head_id")),
    )["id"]


def update_department(department_id, values):
    execute("UPDATE departments SET name = %s, head_id = %s, is_active = %s WHERE id = %s",
            (values["name"], values["head_id"], values["is_active"], department_id))


def create_team(values):
    return fetch_one(
        """INSERT INTO teams (name, department_id, manager_id, parent_team_id)
        VALUES (%s, %s, %s, %s) RETURNING id""",
        (values["name"], values["department_id"], values.get("manager_id"), values.get("parent_team_id")),
    )["id"]


def update_team(team_id, values):
    execute("""UPDATE teams SET name = %s, department_id = %s, manager_id = %s,
        parent_team_id = %s, is_active = %s WHERE id = %s""",
        (values["name"], values["department_id"], values["manager_id"], values["parent_team_id"],
         values["is_active"], team_id))


def subtree(team_id):
    # UNION also terminates if legacy data already contains a cycle.
    return fetch_all("""WITH RECURSIVE descendants AS (
        SELECT id, name, department_id, manager_id, parent_team_id, is_active FROM teams WHERE id = %s
        UNION
        SELECT t.id, t.name, t.department_id, t.manager_id, t.parent_team_id, t.is_active
        FROM teams t JOIN descendants d ON t.parent_team_id = d.id
    ) SELECT * FROM descendants ORDER BY id""", (team_id,))


def teams_of(user_id):
    """The open teams this person is in or manages, their own first."""
    return fetch_all("""SELECT t.id, t.name, t.manager_id, e.id AS employee_id FROM employees e
        JOIN teams t ON t.id = e.team_id OR t.manager_id = e.id
        WHERE e.user_id = %s AND t.is_active ORDER BY t.id IS DISTINCT FROM e.team_id, lower(t.name), t.id""", (user_id,))

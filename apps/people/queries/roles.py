"""Roles that super admins create. The four built-in ones live in permissions.default_roles."""

from apps.common.db.queries import execute, fetch_all, fetch_one

COLUMNS = """r.id, r.name, r.description,
    ARRAY(SELECT p.key FROM role_permissions rp JOIN permissions p ON p.id = rp.permission_id
        WHERE rp.role_id = r.id ORDER BY p.key) AS permissions,
    (SELECT COUNT(*) FROM users u WHERE u.custom_role_id = r.id) AS people"""


def list_roles():
    return fetch_all(f"SELECT {COLUMNS} FROM roles r ORDER BY lower(r.name), r.id")


def get_role(role_id):
    return fetch_one(f"SELECT {COLUMNS} FROM roles r WHERE r.id = %s", (role_id,))


def known_permissions():
    return {row["key"] for row in fetch_all("SELECT key FROM permissions")}


def create(*, name, description, created_by):
    return fetch_one("INSERT INTO roles (name, description, created_by) VALUES (%s, %s, %s) RETURNING id",
                     (name, description, created_by))["id"]


def update(role_id, *, name, description):
    execute("UPDATE roles SET name = %s, description = %s WHERE id = %s", (name, description, role_id))


def set_permissions(role_id, keys):
    execute("""DELETE FROM role_permissions WHERE role_id = %s
        AND permission_id NOT IN (SELECT id FROM permissions WHERE key = ANY(%s))""", (role_id, list(keys)))
    execute("""INSERT INTO role_permissions (role_id, permission_id)
        SELECT %s, id FROM permissions WHERE key = ANY(%s) ON CONFLICT DO NOTHING""", (role_id, list(keys)))


def delete(role_id):
    execute("DELETE FROM roles WHERE id = %s", (role_id,))


def built_in_permissions(role):
    return {row["key"] for row in fetch_all("SELECT key FROM permissions WHERE default_roles ? %s", (role,))}


def set_built_in_permissions(role, keys):
    """default_roles of each permission lists the built-in roles that come with it."""
    execute("""UPDATE permissions SET default_roles = CASE WHEN key = ANY(%s)
            THEN default_roles || to_jsonb(%s::text) ELSE default_roles - %s::text END
        WHERE (default_roles ? %s) <> (key = ANY(%s))""", (list(keys), role, role, role, list(keys)))


def list_built_in_holders(role):
    """People with a created role have the employee role too, but not its access."""
    return [row["id"] for row in fetch_all(
        "SELECT id FROM users WHERE role = %s AND custom_role_id IS NULL ORDER BY id FOR UPDATE", (role,))]


def list_holders(role_id):
    return [row["id"] for row in fetch_all("SELECT id FROM users WHERE custom_role_id = %s ORDER BY id FOR UPDATE", (role_id,))]

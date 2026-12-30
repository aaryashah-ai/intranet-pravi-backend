from apps.common.db.queries import execute, fetch_all, fetch_one


def get_user(user_id):
    return fetch_one("SELECT id, email, name, role, is_active FROM users WHERE id = %s", (user_id,))


def get_permissions(user_id):
    return [row["key"] for row in fetch_all("""SELECT p.key FROM user_permissions up
        JOIN permissions p ON p.id = up.permission_id WHERE up.user_id = %s ORDER BY p.key""", (user_id,))]


def page(*, limit, offset):
    total = fetch_one("SELECT COUNT(*) AS total FROM users")["total"]
    items = fetch_all("SELECT id, email, name, role, is_active FROM users ORDER BY lower(name), id LIMIT %s OFFSET %s", (limit, offset))
    return {"items": items, "total": total, "limit": limit, "offset": offset}


def permission_catalog():
    return fetch_all("""SELECT key, name, description,
        ARRAY(SELECT jsonb_array_elements_text(default_roles)) AS default_roles FROM permissions ORDER BY key""")


def update(user_id, *, name, role):
    execute("UPDATE users SET name = %s, role = %s WHERE id = %s", (name, role, user_id))


def active_super_admin_count():
    return fetch_one("SELECT COUNT(*) AS total FROM users WHERE role = 'super_admin' AND is_active")["total"]

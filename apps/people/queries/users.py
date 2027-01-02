from apps.common.db.queries import execute, fetch_all, fetch_one


COLUMNS = "u.id, u.email, u.name, u.role, u.is_active, u.custom_role_id, r.name AS custom_role_name"
TABLES = "FROM users u LEFT JOIN roles r ON r.id = u.custom_role_id"


def get_user(user_id):
    return fetch_one(f"SELECT {COLUMNS} {TABLES} WHERE u.id = %s", (user_id,))


def get_permissions(user_id):
    return [row["key"] for row in fetch_all("""SELECT p.key FROM user_permissions up
        JOIN permissions p ON p.id = up.permission_id WHERE up.user_id = %s ORDER BY p.key""", (user_id,))]


def page(*, limit, offset):
    total = fetch_one("SELECT COUNT(*) AS total FROM users WHERE NOT is_joining")["total"]
    # New joiners are under New joiners until HR has verified them.
    items = fetch_all(f"SELECT {COLUMNS} {TABLES} WHERE NOT u.is_joining ORDER BY lower(u.name), u.id LIMIT %s OFFSET %s", (limit, offset))
    return {"items": items, "total": total, "limit": limit, "offset": offset}


def permission_catalog():
    """In the order of the grid. The old permissions come last, for screens that were opened before the change."""
    return fetch_all("""SELECT p.key, p.name, p.description, p.area, a.name AS area_name, a.section, p.action, p.needs, p.is_old,
        ARRAY(SELECT jsonb_array_elements_text(p.default_roles)) AS default_roles
        FROM permissions p LEFT JOIN permission_areas a ON a.key = p.area
        ORDER BY a.position, array_position(ARRAY['read', 'create', 'update', 'delete'], p.action), p.key""")


def update(user_id, *, name, role, custom_role_id):
    execute("UPDATE users SET name = %s, role = %s, custom_role_id = %s WHERE id = %s", (name, role, custom_role_id, user_id))


def active_super_admin_count():
    return fetch_one("SELECT COUNT(*) AS total FROM users WHERE role = 'super_admin' AND is_active")["total"]

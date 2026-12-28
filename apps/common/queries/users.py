"""Raw SQL reads for authenticated users and their explicitly granted permissions."""

from uuid import UUID

from apps.common.db.queries import fetch_one


def get_active_user_with_permissions(user_id: UUID) -> dict | None:
    return fetch_one(
        """
        SELECT
            u.id,
            u.email,
            u.name,
            u.role,
            COALESCE(
                array_agg(p.key ORDER BY p.key) FILTER (WHERE p.key IS NOT NULL),
                ARRAY[]::text[]
            ) AS permissions
        FROM users AS u
        LEFT JOIN user_permissions AS up ON up.user_id = u.id
        LEFT JOIN permissions AS p ON p.id = up.permission_id
        WHERE u.id = %s AND u.is_active = TRUE
        GROUP BY u.id
        """,
        (user_id,),
    )

"""Raw SQL reads for authenticated users and their explicitly granted permissions."""

from uuid import UUID

from apps.common.db.queries import fetch_one


def get_active_user_with_permissions(user_id: UUID) -> dict | None:
    """Return an active account. Access ends the day after a person's last working day, in India time."""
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
            ) AS permissions,
            CASE WHEN u.is_joining THEN u.onboarding_id END AS joining_id
        FROM users AS u
        LEFT JOIN user_permissions AS up ON up.user_id = u.id
        LEFT JOIN permissions AS p ON p.id = up.permission_id
        LEFT JOIN employees AS e ON e.user_id = u.id
        WHERE u.id = %s AND u.is_active = TRUE
          AND (e.left_on IS NULL OR e.left_on >= (now() AT TIME ZONE 'Asia/Kolkata')::date)
        GROUP BY u.id
        """,
        (user_id,),
    )

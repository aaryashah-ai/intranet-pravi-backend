-- Team rules that were cleared are not restored.
ALTER TABLE settings ALTER COLUMN member_leave_view SET DEFAULT 'dates';
UPDATE settings SET member_leave_view = 'dates';

CREATE OR REPLACE FUNCTION app_birthdays(range_from date, range_to date) RETURNS TABLE (employee_id uuid, employee_name text, day date)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT e.id, u.name, r.from_day
    FROM leave_requests AS r JOIN employees AS e ON e.id = r.employee_id JOIN users AS u ON u.id = e.user_id
    WHERE app_user_id() IS NOT NULL AND r.leave_type = 'birthday' AND r.status = 'approved'
        AND r.from_day BETWEEN range_from AND range_to AND u.is_active
        AND (e.left_on IS NULL OR e.left_on >= (now() AT TIME ZONE 'Asia/Kolkata')::date)
$$;

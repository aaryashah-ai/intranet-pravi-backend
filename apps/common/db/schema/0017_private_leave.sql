-- Employees no longer see the leave or birthdays of their colleagues. Managers and leave.manage still do.
ALTER TABLE settings ALTER COLUMN member_leave_view SET DEFAULT 'none';
UPDATE settings SET member_leave_view = 'none';
-- Teams with their own, wider rule go back to the company rule.
UPDATE team_settings SET member_leave_view = NULL WHERE member_leave_view IS NOT NULL;

-- Credited birthdays: the day, never the year of birth. Teammates never see them, whatever the team rules say.
CREATE OR REPLACE FUNCTION app_birthdays(range_from date, range_to date) RETURNS TABLE (employee_id uuid, employee_name text, day date)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT e.id, u.name, r.from_day
    FROM app_leave_access() AS a
    JOIN leave_requests AS r ON r.employee_id = a.employee_id
    JOIN employees AS e ON e.id = r.employee_id
    JOIN users AS u ON u.id = e.user_id
    WHERE a.access <> 'teammate' AND r.leave_type = 'birthday' AND r.status = 'approved'
        AND r.from_day BETWEEN range_from AND range_to AND u.is_active
        AND (e.left_on IS NULL OR e.left_on >= (now() AT TIME ZONE 'Asia/Kolkata')::date)
$$;

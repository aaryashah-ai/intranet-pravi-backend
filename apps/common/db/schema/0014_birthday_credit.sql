-- Birthday leave is no longer requested. Someone with leave.manage credits it, for the exact birthday only.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM leave_requests WHERE leave_type = 'birthday' AND status = 'pending') THEN
        RAISE EXCEPTION 'Decide or cancel the waiting birthday requests first';
    END IF;
END $$;
ALTER TABLE leave_requests ADD CONSTRAINT leave_requests_birthday_is_credited
    CHECK (leave_type <> 'birthday' OR status <> 'pending');

DROP POLICY leave_requests_submit ON leave_requests;
CREATE POLICY leave_requests_submit ON leave_requests FOR INSERT
    WITH CHECK (leave_type = 'leave' AND employee_id = (SELECT app_employee_id()));
CREATE POLICY leave_requests_credit_birthday ON leave_requests FOR INSERT
    WITH CHECK (leave_type = 'birthday' AND (SELECT app_has_permission('leave.manage'))
        AND employee_id IS DISTINCT FROM (SELECT app_employee_id()));

-- Credited birthdays are shown to all staff: the day, never the year of birth.
CREATE FUNCTION app_birthdays(range_from date, range_to date) RETURNS TABLE (employee_id uuid, employee_name text, day date)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT e.id, u.name, r.from_day
    FROM leave_requests AS r JOIN employees AS e ON e.id = r.employee_id JOIN users AS u ON u.id = e.user_id
    WHERE app_user_id() IS NOT NULL AND r.leave_type = 'birthday' AND r.status = 'approved'
        AND r.from_day BETWEEN range_from AND range_to AND u.is_active
        AND (e.left_on IS NULL OR e.left_on >= (now() AT TIME ZONE 'Asia/Kolkata')::date)
$$;

-- As in 0013, without birthdays: they have their own list.
CREATE OR REPLACE FUNCTION app_visible_leave(range_from date, range_to date) RETURNS TABLE (
    id uuid, employee_id uuid, employee_name text, job_title text, team_id uuid, leave_type text,
    from_day date, to_day date, days numeric, status text, access text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT r.id, r.employee_id, u.name, e.job_title, e.team_id,
        CASE WHEN a.leave_view = 'details' THEN r.leave_type END,
        CASE WHEN a.leave_view <> 'today' THEN r.from_day END,
        CASE WHEN a.leave_view <> 'today' THEN r.to_day END,
        CASE WHEN a.leave_view <> 'today' THEN r.days END,
        r.status, a.access
    FROM app_leave_access() AS a
    JOIN leave_requests AS r ON r.employee_id = a.employee_id
    JOIN employees AS e ON e.id = r.employee_id
    JOIN users AS u ON u.id = e.user_id
    CROSS JOIN (SELECT (now() AT TIME ZONE 'Asia/Kolkata')::date AS today) AS clock
    WHERE r.leave_type = 'leave' AND r.status IN ('approved', 'pending') AND r.from_day <= range_to AND r.to_day >= range_from
        AND (a.access <> 'teammate' OR (
            r.to_day >= clock.today
            AND (r.status = 'approved' OR a.leave_view = 'details')
            -- Without the range check, asking for other dates would reveal how long the leave lasts.
            AND (a.leave_view <> 'today' OR (clock.today BETWEEN r.from_day AND r.to_day
                AND clock.today BETWEEN range_from AND range_to))))
$$;

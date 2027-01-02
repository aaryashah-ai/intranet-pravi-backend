-- Sick leave that was removed stays removed. Bring it back from the leave policy if it is wanted.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM leave_requests AS r JOIN leave_types AS t ON t.id = r.leave_type_id WHERE t.standard IN ('wfh', 'comp_off'))
        OR EXISTS (SELECT 1 FROM employees WHERE leave_group <> 'consultant') THEN
        RAISE EXCEPTION 'Work from home or comp off has been asked for, or someone is not covered, and undoing this would lose it';
    END IF;
END $$;

CREATE OR REPLACE FUNCTION app_on_approved_leave(target_employee uuid, check_day date) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT COALESCE(SUM(CASE WHEN day_part <> 'full' OR (starts_midday AND check_day = from_day)
        OR (ends_midday AND check_day = to_day) THEN 0.5 ELSE 1 END), 0) >= 1
    FROM leave_requests
    WHERE employee_id = target_employee AND status = 'approved' AND check_day BETWEEN from_day AND to_day
$$;

DROP FUNCTION app_visible_leave(date, date);
CREATE FUNCTION app_visible_leave(range_from date, range_to date) RETURNS TABLE (
    id uuid, employee_id uuid, employee_name text, job_title text, team_id uuid, leave_type text, leave_type_name text,
    from_day date, to_day date, day_part text, starts_midday boolean, ends_midday boolean, days numeric, unpaid_days numeric, status text, access text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT r.id, r.employee_id, u.name, e.job_title, e.team_id,
        CASE WHEN a.leave_view = 'details' THEN r.leave_type END,
        CASE WHEN a.access <> 'teammate' THEN lt.name END,
        CASE WHEN a.leave_view <> 'today' THEN r.from_day END,
        CASE WHEN a.leave_view <> 'today' THEN r.to_day END,
        CASE WHEN a.leave_view <> 'today' THEN r.day_part END,
        CASE WHEN a.leave_view <> 'today' THEN r.starts_midday END,
        CASE WHEN a.leave_view <> 'today' THEN r.ends_midday END,
        CASE WHEN a.leave_view <> 'today' THEN r.days END,
        CASE WHEN a.access <> 'teammate' THEN r.unpaid_days END,
        r.status, a.access
    FROM app_leave_access() AS a
    JOIN leave_requests AS r ON r.employee_id = a.employee_id
    JOIN employees AS e ON e.id = r.employee_id
    JOIN users AS u ON u.id = e.user_id
    LEFT JOIN leave_types AS lt ON lt.id = r.leave_type_id
    CROSS JOIN (SELECT (now() AT TIME ZONE 'Asia/Kolkata')::date AS today) AS clock
    WHERE r.leave_type = 'leave' AND r.status IN ('approved', 'pending') AND r.from_day <= range_to AND r.to_day >= range_from
        AND (a.access <> 'teammate' OR (
            r.to_day >= clock.today
            AND (r.status = 'approved' OR a.leave_view = 'details')
            -- Without the range check, asking for other dates would reveal how long the leave lasts.
            AND (a.leave_view <> 'today' OR (clock.today BETWEEN r.from_day AND r.to_day
                AND clock.today BETWEEN range_from AND range_to))))
$$;

DELETE FROM leave_types WHERE standard IN ('wfh', 'comp_off');
ALTER TABLE leave_types
    DROP CONSTRAINT leave_types_standard_is_per_occasion,
    DROP COLUMN standard,
    DROP COLUMN year_limit;
ALTER TABLE employees DROP COLUMN leave_group;
ALTER TABLE settings DROP COLUMN saturdays_off;

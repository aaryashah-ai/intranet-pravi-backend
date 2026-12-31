-- Leave of more than one day can start at midday on its first day and end at midday on its last. day_part stays for one day.
ALTER TABLE leave_requests
    ADD COLUMN starts_midday boolean NOT NULL DEFAULT false,
    ADD COLUMN ends_midday boolean NOT NULL DEFAULT false,
    ADD CONSTRAINT leave_requests_midday_needs_more_days
        CHECK (NOT (starts_midday OR ends_midday) OR (leave_type = 'leave' AND from_day < to_day AND day_part = 'full'));

-- As in 0018. Someone who is off for half of this day can still decide requests.
CREATE OR REPLACE FUNCTION app_on_approved_leave(target_employee uuid, check_day date) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT COALESCE(SUM(CASE WHEN day_part <> 'full' OR (starts_midday AND check_day = from_day)
        OR (ends_midday AND check_day = to_day) THEN 0.5 ELSE 1 END), 0) >= 1
    FROM leave_requests
    WHERE employee_id = target_employee AND status = 'approved' AND check_day BETWEEN from_day AND to_day
$$;

-- As in 0032, and applicants do not change which halves they asked for.
CREATE OR REPLACE FUNCTION limit_own_leave_decisions() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.employee_id = app_employee_id() AND (
        (NEW.status IS DISTINCT FROM OLD.status AND NOT (NEW.status = 'cancelled'
            AND (OLD.status = 'pending' OR (OLD.status = 'approved' AND OLD.leave_type = 'leave' AND app_is_super_admin()))))
        OR (NEW.unpaid_days <> OLD.unpaid_days AND OLD.status <> 'pending')
        OR (NEW.from_day, NEW.to_day, NEW.day_part, NEW.starts_midday, NEW.ends_midday, NEW.days, NEW.leave_type_id)
            IS DISTINCT FROM (OLD.from_day, OLD.to_day, OLD.day_part, OLD.starts_midday, OLD.ends_midday, OLD.days, OLD.leave_type_id)
    ) THEN
        RAISE EXCEPTION 'Someone else must decide this leave' USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END $$;

-- As in 0026, with the two new columns. The result columns change, so the function has to be created again.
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

-- Leave policy 1.1: who it covers, work from home, comp off, and no separate sick leave.

-- 4.2: the Saturdays of each month that are off, counted from the first. A super admin changes them. Sunday is always off.
ALTER TABLE settings ADD COLUMN saturdays_off smallint[] NOT NULL DEFAULT '{2,4}'
    CHECK (saturdays_off <@ '{1,2,3,4,5}'::smallint[]);

-- 2.1 and 5.6: support functions and interns engaged for under 3 months are not covered, and 6.2: no intern works from home.
ALTER TABLE employees ADD COLUMN leave_group text NOT NULL DEFAULT 'consultant'
    CHECK (leave_group IN ('consultant', 'support', 'intern', 'short_intern'));

-- standard names the types of the policy that have rules of their own. year_limit is the most days in a calendar year.
ALTER TABLE leave_types
    ADD COLUMN standard text UNIQUE CHECK (standard IN ('bereavement', 'maternity', 'paternity', 'wfh', 'comp_off')),
    ADD COLUMN year_limit numeric(4, 1) CHECK (year_limit >= 0 AND year_limit * 2 = trunc(year_limit * 2)),
    ADD CONSTRAINT leave_types_standard_is_per_occasion CHECK (standard IS NULL OR per_occasion);
UPDATE leave_types SET standard = lower(name) WHERE per_occasion;

-- 5.5 and 6: comp off, and work from home for at most 12 days a year and 6 at a time.
INSERT INTO leave_types (name, leave_days, leave_every, starts_on, per_occasion, standard, year_limit)
SELECT added.name, added.days, 'year', DATE '2027-01-01', true, added.standard, added.year_limit
FROM (VALUES ('Work From Home', 6, 'wfh', 12::numeric), ('Comp Off', 1, 'comp_off', NULL))
    AS added(name, days, standard, year_limit)
WHERE NOT EXISTS (SELECT 1 FROM leave_types AS t WHERE t.is_active AND lower(t.name) = lower(added.name));

-- 5.1: illness is personal leave. Earlier requests stay, and waiting ones are still decided.
UPDATE leave_types SET is_active = false
WHERE is_active AND special IS NULL AND NOT per_occasion AND lower(name) IN ('sick', 'sick leave');

-- As in 0036. Someone who works from home is at work, so their requests do not move to HR.
CREATE OR REPLACE FUNCTION app_on_approved_leave(target_employee uuid, check_day date) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT COALESCE(SUM(CASE WHEN day_part <> 'full' OR (starts_midday AND check_day = from_day)
        OR (ends_midday AND check_day = to_day) THEN 0.5 ELSE 1 END), 0) >= 1
    FROM leave_requests AS r
    WHERE employee_id = target_employee AND status = 'approved' AND check_day BETWEEN from_day AND to_day
        AND NOT EXISTS (SELECT 1 FROM leave_types AS t WHERE t.id = r.leave_type_id AND t.standard = 'wfh')
$$;

-- As in 0036, and says which of it is work from home, so that nobody is shown as away.
DROP FUNCTION app_visible_leave(date, date);
CREATE FUNCTION app_visible_leave(range_from date, range_to date) RETURNS TABLE (
    id uuid, employee_id uuid, employee_name text, job_title text, team_id uuid, leave_type text, leave_type_name text,
    from_day date, to_day date, day_part text, starts_midday boolean, ends_midday boolean, days numeric, unpaid_days numeric, status text, access text,
    working boolean)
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
        r.status, a.access, lt.standard IS NOT DISTINCT FROM 'wfh'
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

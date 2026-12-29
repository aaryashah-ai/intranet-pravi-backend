-- Company rules for who sees whose leave. Each team can replace them, and the leave numbers, in team_settings.
ALTER TABLE settings
    ADD COLUMN member_leave_view text NOT NULL DEFAULT 'dates'
        CHECK (member_leave_view IN ('none', 'today', 'dates', 'details')),
    ADD COLUMN manager_leave_scope text NOT NULL DEFAULT 'team'
        CHECK (manager_leave_scope IN ('reports', 'team', 'team_and_below'));

-- An empty value means "use the company value". Zero is a real value.
CREATE TABLE team_settings (
    team_id uuid PRIMARY KEY REFERENCES teams(id) ON DELETE RESTRICT,
    member_leave_view text CHECK (member_leave_view IN ('none', 'today', 'dates', 'details')),
    manager_leave_scope text CHECK (manager_leave_scope IN ('reports', 'team', 'team_and_below')),
    leave_days_per_quarter integer CHECK (leave_days_per_quarter BETWEEN 0 AND 30),
    leave_carry_limit integer CHECK (leave_carry_limit BETWEEN 0 AND 120),
    escalate_after_days integer CHECK (escalate_after_days BETWEEN 1 AND 30),
    updated_by uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX team_settings_updated_by_idx ON team_settings (updated_by);

-- Whose leave the signed-in user may see, and how much. The rule comes from the team of the person shown.
-- in_my_team separates a leave manager's own team from everyone else they can see.
CREATE FUNCTION app_leave_access() RETURNS TABLE (employee_id uuid, access text, leave_view text, in_my_team boolean)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    WITH RECURSIVE viewer AS MATERIALIZED (
        SELECT me.id, me.team_id, app_has_permission('leave.manage') AS is_hr
        FROM (SELECT app_employee_id() AS id) AS found LEFT JOIN employees AS me ON me.id = found.id
    ), teams_below AS (
        SELECT t.id FROM teams AS t JOIN viewer AS v ON t.manager_id = v.id
        UNION -- Also stops if the teams ever form a loop.
        SELECT child.id FROM teams AS child JOIN teams_below AS above ON child.parent_team_id = above.id
    ), people AS (
        SELECT e.id, v.is_hr, e.id = v.id AS is_self,
            e.manager_id = v.id
                OR (rules.manager_scope IN ('team', 'team_and_below') AND t.manager_id = v.id)
                OR (rules.manager_scope = 'team_and_below' AND e.team_id IN (SELECT b.id FROM teams_below AS b))
                AS is_managed,
            e.team_id = v.team_id AND u.is_active
                AND (e.left_on IS NULL OR e.left_on >= (now() AT TIME ZONE 'Asia/Kolkata')::date) AS is_teammate,
            rules.member_view
        FROM employees AS e
        JOIN users AS u ON u.id = e.user_id
        CROSS JOIN viewer AS v
        CROSS JOIN settings AS s
        LEFT JOIN teams AS t ON t.id = e.team_id
        LEFT JOIN team_settings AS ts ON ts.team_id = e.team_id
        CROSS JOIN LATERAL (SELECT COALESCE(ts.member_leave_view, s.member_leave_view) AS member_view,
            COALESCE(ts.manager_leave_scope, s.manager_leave_scope) AS manager_scope) AS rules
    )
    SELECT p.id,
        CASE WHEN p.is_self THEN 'own' WHEN p.is_hr THEN 'hr' WHEN p.is_managed THEN 'manager' ELSE 'teammate' END,
        CASE WHEN p.is_self OR p.is_hr OR p.is_managed THEN 'details' ELSE p.member_view END,
        COALESCE(p.is_self OR p.is_managed OR p.is_teammate, false)
    FROM people AS p
    WHERE p.is_self OR p.is_hr OR p.is_managed OR (p.is_teammate AND p.member_view <> 'none')
$$;

-- Row-level security hides teammates' requests, because a whole row holds the reason. This returns safe
-- columns only, with values the viewer may not see already removed.
CREATE FUNCTION app_visible_leave(range_from date, range_to date) RETURNS TABLE (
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
    WHERE r.status IN ('approved', 'pending') AND r.from_day <= range_to AND r.to_day >= range_from
        AND (a.access <> 'teammate' OR (
            r.to_day >= clock.today
            AND (r.status = 'approved' OR a.leave_view = 'details')
            -- Without the range check, asking for other dates would reveal how long the leave lasts.
            AND (a.leave_view <> 'today' OR (clock.today BETWEEN r.from_day AND r.to_day
                AND clock.today BETWEEN range_from AND range_to))))
$$;

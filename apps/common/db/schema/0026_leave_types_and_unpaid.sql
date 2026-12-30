-- Leave types that a super admin adds, the day of the month on which leave is given, unpaid days, and approving only
-- part of a request.
INSERT INTO permissions (key, name, description, default_roles) VALUES
    ('leave.types', 'Add leave types', 'Add, rename and remove leave types. Needs leave.manage', '["super_admin"]');
INSERT INTO user_permissions (user_id, permission_id, granted_by)
SELECT u.id, p.id, u.id FROM users AS u CROSS JOIN permissions AS p
WHERE p.key = 'leave.types' AND u.role = 'super_admin'
ON CONFLICT (user_id, permission_id) DO NOTHING;

-- Days are given on this day of the first month of a period. Every month has a 28th.
ALTER TABLE settings ADD COLUMN leave_credit_day smallint NOT NULL DEFAULT 1 CHECK (leave_credit_day BETWEEN 1 AND 28);

-- Ordinary leave stays in settings, and birthdays and anniversaries stay fixed. The columns have the same names as in
-- settings, because the same code reads both.
CREATE TABLE leave_types (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name text NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 60),
    leave_days numeric(4, 1) NOT NULL CHECK (leave_days BETWEEN 0 AND 120 AND leave_days * 2 = trunc(leave_days * 2)),
    leave_every text NOT NULL CHECK (leave_every IN ('month', 'quarter', 'half_year', 'year')),
    leave_credit_day smallint NOT NULL DEFAULT 1 CHECK (leave_credit_day BETWEEN 1 AND 28),
    leave_next_days numeric(4, 1) CHECK (leave_next_days >= 0 AND leave_next_days * 2 = trunc(leave_next_days * 2)),
    leave_next_every text CHECK (leave_next_every IN ('month', 'quarter', 'half_year', 'year')),
    leave_next_from date,
    leave_carry_limit integer NOT NULL DEFAULT 0 CHECK (leave_carry_limit BETWEEN 0 AND 120),
    starts_on date NOT NULL, -- Periods that began before this day are not credited by the daily job.
    is_active boolean NOT NULL DEFAULT true, -- A removed type keeps its history.
    created_by uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT leave_types_next_complete
        CHECK (num_nonnulls(leave_next_days, leave_next_every, leave_next_from) IN (0, 3))
);
CREATE UNIQUE INDEX leave_types_name_ci_uq ON leave_types (lower(name)) WHERE is_active;
CREATE INDEX leave_types_created_by_idx ON leave_types (created_by);

-- leave_type stays 'leave' for everything people ask for. leave_type_id says which type, and NULL is ordinary leave.
ALTER TABLE leave_requests
    ADD COLUMN leave_type_id uuid REFERENCES leave_types(id) ON DELETE RESTRICT,
    -- The part of days that the balance does not cover. Counted by app_recount_unpaid while the request waits.
    ADD COLUMN unpaid_days numeric(6, 2) NOT NULL DEFAULT 0,
    -- What was asked for, when only part of it was approved. from_day, to_day and days are what was approved.
    ADD COLUMN asked_from_day date,
    ADD COLUMN asked_to_day date,
    ADD COLUMN asked_days numeric(6, 2),
    ADD CONSTRAINT leave_requests_type_is_requested CHECK (leave_type_id IS NULL OR leave_type = 'leave'),
    ADD CONSTRAINT leave_requests_unpaid_is_part CHECK (unpaid_days BETWEEN 0 AND days AND (unpaid_days = 0 OR leave_type = 'leave')),
    ADD CONSTRAINT leave_requests_asked_for_more CHECK (
        num_nonnulls(asked_from_day, asked_to_day, asked_days) = 0
        OR (num_nonnulls(asked_from_day, asked_to_day, asked_days) = 3
            AND asked_from_day <= from_day AND asked_to_day >= to_day AND asked_days > days));
CREATE INDEX leave_requests_type_idx ON leave_requests (leave_type_id);

ALTER TABLE leave_entries ADD COLUMN leave_type_id uuid REFERENCES leave_types(id) ON DELETE RESTRICT;
CREATE INDEX leave_entries_type_idx ON leave_entries (leave_type_id);
DROP INDEX leave_entries_one_credit_per_period_uq;
DROP INDEX leave_entries_one_expiry_per_year_uq;
CREATE UNIQUE INDEX leave_entries_one_credit_per_period_uq
    ON leave_entries (employee_id, leave_type_id, period) NULLS NOT DISTINCT WHERE kind = 'quarter_credit';
CREATE UNIQUE INDEX leave_entries_one_expiry_per_year_uq
    ON leave_entries (employee_id, leave_type_id, period) NULLS NOT DISTINCT WHERE kind = 'year_end_expiry';

-- Waiting requests share the balance in the order in which they were sent, and what it does not cover is unpaid.
-- Called after every change of a balance, also by people who may not change requests. It only ever stores this count.
CREATE FUNCTION app_recount_unpaid(target_employee uuid) RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    WITH balance AS (
        SELECT leave_type_id, SUM(days) AS days FROM leave_entries WHERE employee_id = target_employee GROUP BY leave_type_id
    ), waiting AS (
        SELECT r.id, r.days, COALESCE(b.days, 0) - COALESCE(SUM(r.days) OVER (
            PARTITION BY r.leave_type_id ORDER BY r.requested_at, r.id ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING), 0) AS left_over
        FROM leave_requests AS r LEFT JOIN balance AS b ON b.leave_type_id IS NOT DISTINCT FROM r.leave_type_id
        WHERE r.employee_id = target_employee AND r.status = 'pending' AND r.leave_type = 'leave'
    )
    UPDATE leave_requests AS r SET unpaid_days = w.days - LEAST(w.days, GREATEST(w.left_over, 0))
    FROM waiting AS w
    WHERE w.id = r.id AND r.unpaid_days <> w.days - LEAST(w.days, GREATEST(w.left_over, 0))
$$;

-- As in 0020, and applicants do not change how much they asked for, or how much of it is unpaid once it is decided.
CREATE OR REPLACE FUNCTION limit_own_leave_decisions() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.employee_id = app_employee_id() AND (
        (NEW.status IS DISTINCT FROM OLD.status AND NOT (OLD.status = 'pending' AND NEW.status = 'cancelled'))
        OR (NEW.unpaid_days <> OLD.unpaid_days AND OLD.status <> 'pending')
        OR (NEW.from_day, NEW.to_day, NEW.days, NEW.leave_type_id) IS DISTINCT FROM (OLD.from_day, OLD.to_day, OLD.days, OLD.leave_type_id)
    ) THEN
        RAISE EXCEPTION 'Someone else must decide this leave' USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER leave_requests_own_decisions ON leave_requests;
CREATE TRIGGER leave_requests_own_decisions BEFORE UPDATE ON leave_requests
    FOR EACH ROW EXECUTE FUNCTION limit_own_leave_decisions();

-- As in 0024. Unpaid days never touch the balance, and the entry belongs to the type of the leave.
ALTER POLICY leave_entries_append ON leave_entries WITH CHECK (
    created_by = (SELECT app_user_id()) AND (
        (SELECT app_has_permission('leave.manage'))
        OR EXISTS (SELECT 1 FROM leave_requests AS r
            WHERE r.id = leave_entries.request_id AND r.employee_id = leave_entries.employee_id
            AND r.leave_type_id IS NOT DISTINCT FROM leave_entries.leave_type_id
            AND r.employee_id IS DISTINCT FROM (SELECT app_employee_id())
            AND ((leave_entries.kind = 'leave_taken' AND leave_entries.days = r.unpaid_days - r.days
                    AND (r.approver_id = (SELECT app_employee_id()) OR (SELECT app_has_permission('leave.approve'))))
                OR (leave_entries.kind = 'correction' AND r.status = 'cancelled' AND leave_entries.days = r.days - r.unpaid_days
                    AND leave_entries.reversal_of = r.id
                    AND (app_decides_withdrawal(r.id) OR (SELECT app_has_permission('leave.approve'))))))
    )
);

-- As app_pending_leave in 0019, for each type and with unpaid days. The requests themselves stay closed to leave.view.
DROP FUNCTION app_pending_leave();
CREATE FUNCTION app_leave_days() RETURNS TABLE (
    employee_id uuid, leave_type_id uuid, pending_days numeric, pending_unpaid numeric, unpaid_days numeric)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT r.employee_id, r.leave_type_id,
        COALESCE(SUM(r.days) FILTER (WHERE r.status = 'pending'), 0),
        COALESCE(SUM(r.unpaid_days) FILTER (WHERE r.status = 'pending'), 0),
        COALESCE(SUM(r.unpaid_days) FILTER (WHERE r.status = 'approved'), 0)
    FROM leave_requests AS r
    WHERE r.status IN ('pending', 'approved') AND r.leave_type = 'leave'
        AND (r.employee_id = (SELECT app_employee_id()) OR (SELECT app_has_permission('leave.manage'))
            OR (SELECT app_has_permission('leave.view')))
    GROUP BY r.employee_id, r.leave_type_id
$$;

-- As in 0018. The name of a type can say something about someone's health, so teammates never see it.
DROP FUNCTION app_visible_leave(date, date);
CREATE FUNCTION app_visible_leave(range_from date, range_to date) RETURNS TABLE (
    id uuid, employee_id uuid, employee_name text, job_title text, team_id uuid, leave_type text, leave_type_name text,
    from_day date, to_day date, day_part text, days numeric, unpaid_days numeric, status text, access text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT r.id, r.employee_id, u.name, e.job_title, e.team_id,
        CASE WHEN a.leave_view = 'details' THEN r.leave_type END,
        CASE WHEN a.access <> 'teammate' THEN lt.name END,
        CASE WHEN a.leave_view <> 'today' THEN r.from_day END,
        CASE WHEN a.leave_view <> 'today' THEN r.to_day END,
        CASE WHEN a.leave_view <> 'today' THEN r.day_part END,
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

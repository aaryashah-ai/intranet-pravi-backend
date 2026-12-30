-- Stops while anything exists that the older version cannot hold.
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM leave_types)
        OR EXISTS (SELECT 1 FROM leave_requests WHERE unpaid_days > 0 OR asked_days IS NOT NULL) THEN
        RAISE EXCEPTION 'There are added leave types, unpaid days or partly approved requests';
    END IF;
END $$;
DROP FUNCTION app_visible_leave(date, date);
CREATE FUNCTION app_visible_leave(range_from date, range_to date) RETURNS TABLE (
    id uuid, employee_id uuid, employee_name text, job_title text, team_id uuid, leave_type text,
    from_day date, to_day date, day_part text, days numeric, status text, access text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT r.id, r.employee_id, u.name, e.job_title, e.team_id,
        CASE WHEN a.leave_view = 'details' THEN r.leave_type END,
        CASE WHEN a.leave_view <> 'today' THEN r.from_day END,
        CASE WHEN a.leave_view <> 'today' THEN r.to_day END,
        CASE WHEN a.leave_view <> 'today' THEN r.day_part END,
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
DROP FUNCTION app_leave_days();
CREATE FUNCTION app_pending_leave() RETURNS TABLE (employee_id uuid, days numeric)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT r.employee_id, SUM(r.days) FROM leave_requests AS r
    WHERE r.status = 'pending' AND r.leave_type = 'leave'
        AND (r.employee_id = (SELECT app_employee_id()) OR (SELECT app_has_permission('leave.manage'))
            OR (SELECT app_has_permission('leave.view')))
    GROUP BY r.employee_id
$$;
ALTER POLICY leave_entries_append ON leave_entries WITH CHECK (
    created_by = (SELECT app_user_id()) AND (
        (SELECT app_has_permission('leave.manage'))
        OR EXISTS (SELECT 1 FROM leave_requests AS r
            WHERE r.id = leave_entries.request_id AND r.employee_id = leave_entries.employee_id
            AND r.employee_id IS DISTINCT FROM (SELECT app_employee_id())
            AND ((leave_entries.kind = 'leave_taken' AND leave_entries.days = -r.days
                    AND (r.approver_id = (SELECT app_employee_id()) OR (SELECT app_has_permission('leave.approve'))))
                OR (leave_entries.kind = 'correction' AND r.status = 'cancelled' AND leave_entries.days = r.days
                    AND leave_entries.reversal_of = r.id
                    AND (app_decides_withdrawal(r.id) OR (SELECT app_has_permission('leave.approve'))))))
    )
);
CREATE OR REPLACE FUNCTION limit_own_leave_decisions() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.status IS DISTINCT FROM OLD.status AND OLD.employee_id = app_employee_id()
        AND NOT (OLD.status = 'pending' AND NEW.status = 'cancelled') THEN
        RAISE EXCEPTION 'Someone else must decide this leave' USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER leave_requests_own_decisions ON leave_requests;
CREATE TRIGGER leave_requests_own_decisions BEFORE UPDATE OF status ON leave_requests
    FOR EACH ROW EXECUTE FUNCTION limit_own_leave_decisions();
DROP FUNCTION app_recount_unpaid(uuid);
DROP INDEX leave_entries_one_credit_per_period_uq;
DROP INDEX leave_entries_one_expiry_per_year_uq;
ALTER TABLE leave_entries DROP COLUMN leave_type_id;
CREATE UNIQUE INDEX leave_entries_one_credit_per_period_uq ON leave_entries (employee_id, period) WHERE kind = 'quarter_credit';
CREATE UNIQUE INDEX leave_entries_one_expiry_per_year_uq ON leave_entries (employee_id, period) WHERE kind = 'year_end_expiry';
ALTER TABLE leave_requests
    DROP CONSTRAINT leave_requests_type_is_requested, DROP CONSTRAINT leave_requests_unpaid_is_part,
    DROP CONSTRAINT leave_requests_asked_for_more,
    DROP COLUMN leave_type_id, DROP COLUMN unpaid_days, DROP COLUMN asked_from_day, DROP COLUMN asked_to_day, DROP COLUMN asked_days;
DROP TABLE leave_types;
ALTER TABLE settings DROP COLUMN leave_credit_day;
DELETE FROM role_permissions WHERE permission_id = (SELECT id FROM permissions WHERE key = 'leave.types');
DELETE FROM user_permissions WHERE permission_id = (SELECT id FROM permissions WHERE key = 'leave.types');
DELETE FROM permissions WHERE key = 'leave.types';

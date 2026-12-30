-- Leave of a super admin needs no approval. It is saved as approved, without an approver.
ALTER TABLE leave_requests ALTER COLUMN approver_id DROP NOT NULL,
    ADD CONSTRAINT leave_requests_waits_for_someone CHECK (approver_id IS NOT NULL OR status <> 'pending');

CREATE FUNCTION app_is_super_admin() RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT EXISTS (SELECT 1 FROM users WHERE id = app_user_id() AND role = 'super_admin' AND is_active)
$$;

-- As in 0014. Everyone else can only save a request that waits. Super admins always hold leave.manage, so
-- leave_entries_append already lets them take the days off their balance.
ALTER POLICY leave_requests_submit ON leave_requests WITH CHECK (
    leave_type = 'leave' AND employee_id = (SELECT app_employee_id())
    AND (status = 'pending' OR (status = 'approved' AND approver_id IS NULL
        AND decided_by = (SELECT app_user_id()) AND (SELECT app_is_super_admin()))));

-- As in 0026, and a super admin takes back their own leave. Birthdays and anniversaries still need someone else.
CREATE OR REPLACE FUNCTION limit_own_leave_decisions() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.employee_id = app_employee_id() AND (
        (NEW.status IS DISTINCT FROM OLD.status AND NOT (NEW.status = 'cancelled'
            AND (OLD.status = 'pending' OR (OLD.status = 'approved' AND OLD.leave_type = 'leave' AND app_is_super_admin()))))
        OR (NEW.unpaid_days <> OLD.unpaid_days AND OLD.status <> 'pending')
        OR (NEW.from_day, NEW.to_day, NEW.days, NEW.leave_type_id) IS DISTINCT FROM (OLD.from_day, OLD.to_day, OLD.days, OLD.leave_type_id)
    ) THEN
        RAISE EXCEPTION 'Someone else must decide this leave' USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END $$;

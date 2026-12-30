-- Stops while there is leave without an approver, which the older version cannot hold.
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM leave_requests WHERE approver_id IS NULL) THEN
        RAISE EXCEPTION 'There is leave of a super admin that had no approver';
    END IF;
END $$;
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
ALTER POLICY leave_requests_submit ON leave_requests
    WITH CHECK (leave_type = 'leave' AND employee_id = (SELECT app_employee_id()));
DROP FUNCTION app_is_super_admin();
ALTER TABLE leave_requests DROP CONSTRAINT leave_requests_waits_for_someone, ALTER COLUMN approver_id SET NOT NULL;

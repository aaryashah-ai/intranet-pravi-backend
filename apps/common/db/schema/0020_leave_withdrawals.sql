-- Approved leave is no longer withdrawn by the applicant alone. They ask, and an approver decides.
CREATE TABLE leave_withdrawals (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    request_id uuid NOT NULL REFERENCES leave_requests(id) ON DELETE RESTRICT,
    reason text NOT NULL CHECK (length(btrim(reason)) > 0),
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected')),
    approver_id uuid NOT NULL REFERENCES employees(id) ON DELETE RESTRICT,
    escalated_at timestamptz,
    requested_at timestamptz NOT NULL DEFAULT now(),
    decided_by uuid REFERENCES users(id) ON DELETE RESTRICT,
    decided_at timestamptz,
    decision_note text,
    CONSTRAINT leave_withdrawals_decision_fields CHECK (
        (status = 'pending' AND decided_by IS NULL AND decided_at IS NULL)
        OR (status <> 'pending' AND decided_by IS NOT NULL AND decided_at IS NOT NULL)),
    CONSTRAINT leave_withdrawals_rejection_has_reason 
        CHECK (status <> 'rejected' OR length(btrim(COALESCE(decision_note, ''))) > 0)
);
CREATE UNIQUE INDEX leave_withdrawals_one_waiting_uq ON leave_withdrawals (request_id) WHERE status = 'pending';
CREATE INDEX leave_withdrawals_request_idx ON leave_withdrawals (request_id, requested_at);
CREATE INDEX leave_withdrawals_approver_idx ON leave_withdrawals (approver_id, status);
CREATE INDEX leave_withdrawals_decided_by_idx ON leave_withdrawals (decided_by);

-- The approver of a withdrawal can be someone else than the approver of the leave.
CREATE FUNCTION app_decides_withdrawal(target_request uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT EXISTS (SELECT 1 FROM leave_withdrawals
        WHERE request_id = target_request AND approver_id = app_employee_id())
$$;
CREATE FUNCTION app_withdrawal_waiting(target_request uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT EXISTS (SELECT 1 FROM leave_withdrawals WHERE request_id = target_request AND status = 'pending')
$$;
CREATE OR REPLACE FUNCTION app_approves_for(target_employee uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT EXISTS (SELECT 1 FROM leave_requests AS r
        WHERE r.employee_id = target_employee
            AND (r.approver_id = app_employee_id() OR app_decides_withdrawal(r.id)))
$$;

ALTER POLICY leave_requests_read ON leave_requests USING (
    employee_id = (SELECT app_employee_id()) OR approver_id = (SELECT app_employee_id())
    OR (SELECT app_has_permission('leave.manage')) OR app_manages(employee_id) OR app_is_leave_cc(id)
    OR app_decides_withdrawal(id)
);
ALTER POLICY leave_requests_change ON leave_requests USING (
    employee_id = (SELECT app_employee_id()) OR approver_id = (SELECT app_employee_id())
    OR (SELECT app_has_permission('leave.manage')) OR app_decides_withdrawal(id)
);
-- A policy cannot compare the old row with the new one, so this trigger limits what applicants do to their own
-- leave, whatever access they have: withdraw it while it waits, and nothing else.
CREATE FUNCTION limit_own_leave_decisions() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.status IS DISTINCT FROM OLD.status AND OLD.employee_id = app_employee_id()
        AND NOT (OLD.status = 'pending' AND NEW.status = 'cancelled') THEN
        RAISE EXCEPTION 'Someone else must decide this leave' USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER leave_requests_own_decisions BEFORE UPDATE OF status ON leave_requests
    FOR EACH ROW EXECUTE FUNCTION limit_own_leave_decisions();

-- An approver debits the leave they approve, and records the refund for a withdrawal they approve. Employees can
-- no longer record a refund for themselves.
ALTER POLICY leave_entries_append ON leave_entries WITH CHECK (
    created_by = (SELECT app_user_id()) AND (
        (SELECT app_has_permission('leave.manage'))
        OR EXISTS (SELECT 1 FROM leave_requests AS r
            WHERE r.id = leave_entries.request_id AND r.employee_id = leave_entries.employee_id
            AND r.employee_id IS DISTINCT FROM (SELECT app_employee_id())
            AND ((leave_entries.kind = 'leave_taken' AND r.approver_id = (SELECT app_employee_id()))
                OR (leave_entries.kind = 'correction' AND r.status = 'cancelled' AND leave_entries.days = r.days
                    AND leave_entries.reversal_of = r.id AND app_decides_withdrawal(r.id))))
    )
);

ALTER TABLE leave_withdrawals ENABLE ROW LEVEL SECURITY;
-- Colleagues who were only copied do not see the withdrawal or its reason.
CREATE POLICY leave_withdrawals_read ON leave_withdrawals FOR SELECT USING (
    approver_id = (SELECT app_employee_id()) OR (SELECT app_has_permission('leave.manage'))
    OR EXISTS (SELECT 1 FROM leave_requests AS r WHERE r.id = leave_withdrawals.request_id
        AND ((SELECT app_employee_id()) IN (r.employee_id, r.approver_id) OR app_manages(r.employee_id)))
);
CREATE POLICY leave_withdrawals_ask ON leave_withdrawals FOR INSERT WITH CHECK (
    status = 'pending' AND approver_id IS DISTINCT FROM (SELECT app_employee_id())
    AND EXISTS (SELECT 1 FROM leave_requests AS r WHERE r.id = leave_withdrawals.request_id
        AND r.employee_id = (SELECT app_employee_id()) AND r.leave_type = 'leave' AND r.status = 'approved')
);
CREATE POLICY leave_withdrawals_decide ON leave_withdrawals FOR UPDATE USING (
    (approver_id = (SELECT app_employee_id()) OR (SELECT app_has_permission('leave.manage')))
    AND EXISTS (SELECT 1 FROM leave_requests AS r WHERE r.id = leave_withdrawals.request_id
        AND r.employee_id IS DISTINCT FROM (SELECT app_employee_id()))
);

-- As in 0011: people admins without leave access move what is waiting when a manager changes.
ALTER POLICY leave_requests_reassign_read ON leave_requests USING (
    current_setting('app.leave_reassignment', true) = 'on' AND (status = 'pending' OR app_withdrawal_waiting(id))
);
CREATE POLICY leave_withdrawals_reassign_read ON leave_withdrawals FOR SELECT
    USING (status = 'pending' AND current_setting('app.leave_reassignment', true) = 'on');
CREATE POLICY leave_withdrawals_reassign ON leave_withdrawals FOR UPDATE
    USING (status = 'pending' AND current_setting('app.leave_reassignment', true) = 'on');

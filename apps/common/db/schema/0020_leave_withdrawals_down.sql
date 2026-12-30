DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM leave_withdrawals) THEN
        RAISE EXCEPTION 'Withdrawal requests exist, and going back would lose them';
    END IF;
END $$;
ALTER POLICY leave_requests_reassign_read ON leave_requests
    USING (status = 'pending' AND current_setting('app.leave_reassignment', true) = 'on');
ALTER POLICY leave_entries_append ON leave_entries WITH CHECK (
    created_by = (SELECT app_user_id()) AND (
        (SELECT app_has_permission('leave.manage'))
        OR EXISTS (SELECT 1 FROM leave_requests r
            WHERE r.id = leave_entries.request_id AND r.employee_id = leave_entries.employee_id
            AND ((leave_entries.kind = 'leave_taken' AND r.approver_id = (SELECT app_employee_id()))
                OR (leave_entries.kind = 'correction' AND r.employee_id = (SELECT app_employee_id())
                    AND r.status = 'cancelled' AND leave_entries.days = r.days)))
    )
);
DROP TRIGGER leave_requests_own_decisions ON leave_requests;
DROP FUNCTION limit_own_leave_decisions();
ALTER POLICY leave_requests_change ON leave_requests USING (
    employee_id = (SELECT app_employee_id()) OR approver_id = (SELECT app_employee_id())
    OR (SELECT app_has_permission('leave.manage'))
);
ALTER POLICY leave_requests_read ON leave_requests USING (
    employee_id = (SELECT app_employee_id()) OR approver_id = (SELECT app_employee_id())
    OR (SELECT app_has_permission('leave.manage')) OR app_manages(employee_id) OR app_is_leave_cc(id)
);
CREATE OR REPLACE FUNCTION app_approves_for(target_employee uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT EXISTS (SELECT 1 FROM leave_requests
        WHERE employee_id = target_employee AND approver_id = app_employee_id())
$$;
DROP TABLE leave_withdrawals;
DROP FUNCTION app_decides_withdrawal(uuid);
DROP FUNCTION app_withdrawal_waiting(uuid);

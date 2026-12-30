-- Holidays go back to leave.manage, and only leave.manage sees the balances of others.
DROP FUNCTION app_pending_leave();
ALTER POLICY leave_entries_read ON leave_entries USING (
    employee_id = (SELECT app_employee_id()) OR (SELECT app_has_permission('leave.manage'))
    OR app_approves_for(employee_id)
);
DELETE FROM user_permissions WHERE permission_id IN (SELECT id FROM permissions WHERE key IN ('leave.view', 'holidays.manage'));
DELETE FROM permissions WHERE key IN ('leave.view', 'holidays.manage');

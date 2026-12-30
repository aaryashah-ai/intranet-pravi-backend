-- Looking at balances and changing holidays each get their own permission. Admins get both, without leave.manage,
-- which also changes balances and the leave policy.
INSERT INTO permissions (key, name, description, default_roles) VALUES
    ('leave.view', 'View leave balances', 'See the leave balance of everyone, never the reasons for their leave',
     '["admin", "hr", "super_admin"]'),
    ('holidays.manage', 'Manage holidays', 'Add, change and remove company holidays', '["admin", "hr", "super_admin"]');

-- Existing accounts get what their role now comes with. Anyone who could change holidays through leave.manage still can.
INSERT INTO user_permissions (user_id, permission_id, granted_by)
SELECT u.id, p.id, COALESCE((SELECT id FROM users WHERE role = 'super_admin' ORDER BY is_active DESC, id LIMIT 1), u.id)
FROM users AS u CROSS JOIN permissions AS p
WHERE (p.key IN ('leave.view', 'holidays.manage') AND p.default_roles ? u.role)
    OR (p.key = 'holidays.manage' AND EXISTS (
        SELECT 1 FROM user_permissions AS up JOIN permissions AS held ON held.id = up.permission_id
        WHERE up.user_id = u.id AND held.key = 'leave.manage'))
ON CONFLICT (user_id, permission_id) DO NOTHING;

ALTER POLICY leave_entries_read ON leave_entries USING (
    employee_id = (SELECT app_employee_id()) OR (SELECT app_has_permission('leave.manage'))
    OR (SELECT app_has_permission('leave.view')) OR app_approves_for(employee_id)
);

-- Days waiting for approval are part of a balance. The requests themselves stay closed to leave.view, because
-- a row also holds the reason.
CREATE FUNCTION app_pending_leave() RETURNS TABLE (employee_id uuid, days numeric)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT r.employee_id, SUM(r.days) FROM leave_requests AS r
    WHERE r.status = 'pending' AND r.leave_type = 'leave'
        AND (r.employee_id = (SELECT app_employee_id()) OR (SELECT app_has_permission('leave.manage'))
            OR (SELECT app_has_permission('leave.view')))
    GROUP BY r.employee_id
$$;

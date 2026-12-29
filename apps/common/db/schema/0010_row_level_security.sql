-- Second layer behind service checks: a query that forgets its filter still returns only permitted rows.
-- It does not stop someone who can run arbitrary SQL, because they could set app.current_user_id themselves.
-- Table owners and superusers bypass these policies. deployment/sql/roles.sql creates the restricted roles.
CREATE FUNCTION app_user_id() RETURNS uuid LANGUAGE sql STABLE AS $$
    SELECT nullif(current_setting('app.current_user_id', true), '')::uuid
$$;

-- SECURITY DEFINER lets policies look up relationships without recursing into other policies.
CREATE FUNCTION app_employee_id() RETURNS uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT id FROM employees WHERE user_id = app_user_id()
$$;
CREATE FUNCTION app_has_permission(permission_key text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT EXISTS (SELECT 1 FROM users u JOIN user_permissions up ON up.user_id = u.id
        JOIN permissions p ON p.id = up.permission_id
        WHERE u.id = app_user_id() AND u.is_active AND p.key = permission_key)
$$;
CREATE FUNCTION app_manages(target_employee uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT EXISTS (SELECT 1 FROM employees e LEFT JOIN teams t ON t.id = e.team_id
        WHERE e.id = target_employee AND app_employee_id() IN (e.manager_id, t.manager_id))
$$;
CREATE FUNCTION app_approves_for(target_employee uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT EXISTS (SELECT 1 FROM leave_requests
        WHERE employee_id = target_employee AND approver_id = app_employee_id())
$$;
CREATE FUNCTION app_is_leave_cc(target_request uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT EXISTS (SELECT 1 FROM leave_request_cc
        WHERE leave_request_id = target_request AND employee_id = app_employee_id())
$$;
-- Applicants may learn only whether their approver is away, never the approver's leave details.
CREATE FUNCTION app_on_approved_leave(target_employee uuid, check_day date) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT EXISTS (SELECT 1 FROM leave_requests WHERE employee_id = target_employee
        AND status = 'approved' AND check_day BETWEEN from_day AND to_day)
$$;

ALTER TABLE leave_requests ENABLE ROW LEVEL SECURITY;
CREATE POLICY leave_requests_read ON leave_requests FOR SELECT USING (
    employee_id = (SELECT app_employee_id()) OR approver_id = (SELECT app_employee_id())
    OR (SELECT app_has_permission('leave.manage')) OR app_manages(employee_id) OR app_is_leave_cc(id)
);
CREATE POLICY leave_requests_submit ON leave_requests FOR INSERT WITH CHECK (employee_id = (SELECT app_employee_id()));
CREATE POLICY leave_requests_change ON leave_requests FOR UPDATE USING (
    employee_id = (SELECT app_employee_id()) OR approver_id = (SELECT app_employee_id())
    OR (SELECT app_has_permission('leave.manage'))
);

ALTER TABLE leave_entries ENABLE ROW LEVEL SECURITY;
CREATE POLICY leave_entries_read ON leave_entries FOR SELECT USING (
    employee_id = (SELECT app_employee_id()) OR (SELECT app_has_permission('leave.manage'))
    OR app_approves_for(employee_id)
);
-- An approver may only debit their own request; an employee may only record the refund for their own request.
CREATE POLICY leave_entries_append ON leave_entries FOR INSERT WITH CHECK (
    created_by = (SELECT app_user_id()) AND (
        (SELECT app_has_permission('leave.manage'))
        OR EXISTS (SELECT 1 FROM leave_requests r
            WHERE r.id = leave_entries.request_id AND r.employee_id = leave_entries.employee_id
            AND ((leave_entries.kind = 'leave_taken' AND r.approver_id = (SELECT app_employee_id()))
                OR (leave_entries.kind = 'correction' AND r.employee_id = (SELECT app_employee_id())
                    AND r.status = 'cancelled' AND leave_entries.days = r.days)))
    )
);

ALTER TABLE notifications ENABLE ROW LEVEL SECURITY;
CREATE POLICY notifications_read ON notifications FOR SELECT USING (user_id = (SELECT app_user_id()));
CREATE POLICY notifications_mark_read ON notifications FOR UPDATE USING (user_id = (SELECT app_user_id()));
-- Workflows notify other people, including from anonymous job applications that have no user.
CREATE POLICY notifications_send ON notifications FOR INSERT WITH CHECK (true);

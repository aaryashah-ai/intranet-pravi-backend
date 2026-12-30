-- Seeing and deciding leave requests go back to leave.manage. Stops while someone has only one of the three.
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM users AS u WHERE (SELECT COUNT(*) FROM user_permissions AS up
            JOIN permissions AS p ON p.id = up.permission_id
            WHERE up.user_id = u.id AND p.key IN ('leave.manage', 'leave.requests', 'leave.approve')) IN (1, 2)) THEN
        RAISE EXCEPTION 'Someone has only part of the leave access that leave.manage used to be';
    END IF;
END $$;
CREATE OR REPLACE FUNCTION app_leave_access() RETURNS TABLE (employee_id uuid, access text, leave_view text, in_my_team boolean)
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
DROP FUNCTION app_has_leave_on(uuid, date);
ALTER POLICY leave_requests_read ON leave_requests USING (
    employee_id = (SELECT app_employee_id()) OR approver_id = (SELECT app_employee_id())
    OR (SELECT app_has_permission('leave.manage')) OR app_manages(employee_id) OR app_is_leave_cc(id)
    OR app_decides_withdrawal(id)
);
ALTER POLICY leave_requests_change ON leave_requests USING (
    employee_id = (SELECT app_employee_id()) OR approver_id = (SELECT app_employee_id())
    OR (SELECT app_has_permission('leave.manage')) OR app_decides_withdrawal(id)
);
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
ALTER POLICY leave_entries_read ON leave_entries USING (
    employee_id = (SELECT app_employee_id()) OR (SELECT app_has_permission('leave.manage'))
    OR (SELECT app_has_permission('leave.view')) OR app_approves_for(employee_id)
);
ALTER POLICY leave_withdrawals_read ON leave_withdrawals USING (
    approver_id = (SELECT app_employee_id()) OR (SELECT app_has_permission('leave.manage'))
    OR EXISTS (SELECT 1 FROM leave_requests AS r WHERE r.id = leave_withdrawals.request_id
        AND ((SELECT app_employee_id()) IN (r.employee_id, r.approver_id) OR app_manages(r.employee_id)))
);
ALTER POLICY leave_withdrawals_decide ON leave_withdrawals USING (
    (approver_id = (SELECT app_employee_id()) OR (SELECT app_has_permission('leave.manage')))
    AND EXISTS (SELECT 1 FROM leave_requests AS r WHERE r.id = leave_withdrawals.request_id
        AND r.employee_id IS DISTINCT FROM (SELECT app_employee_id()))
);
ALTER POLICY leave_documents_read ON leave_documents USING (EXISTS (
    SELECT 1 FROM leave_requests AS r WHERE r.id = leave_documents.request_id AND (
        r.employee_id = (SELECT app_employee_id()) OR r.approver_id = (SELECT app_employee_id())
        OR (SELECT app_has_permission('leave.manage')) OR app_manages(r.employee_id))
));
DELETE FROM user_permissions WHERE permission_id IN (SELECT id FROM permissions WHERE key IN ('leave.requests', 'leave.approve'));
DELETE FROM permissions WHERE key IN ('leave.requests', 'leave.approve');
UPDATE permissions SET description = 'Manage holidays, corrections, and escalated leave' WHERE key = 'leave.manage';

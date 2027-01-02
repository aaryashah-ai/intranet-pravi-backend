-- The policies and functions as they were before 0043, then the new permissions go.

ALTER POLICY leave_requests_read ON leave_requests
    USING (((employee_id = ( SELECT app_employee_id() AS app_employee_id)) OR (approver_id = ( SELECT app_employee_id() AS app_employee_id)) OR ( SELECT app_has_permission('leave.requests'::text) AS app_has_permission) OR app_manages(employee_id) OR app_is_leave_cc(id) OR app_decides_withdrawal(id) OR ((leave_type <> 'leave'::text) AND ( SELECT app_has_permission('leave.manage'::text) AS app_has_permission))));

ALTER POLICY leave_requests_change ON leave_requests
    USING (((employee_id = ( SELECT app_employee_id() AS app_employee_id)) OR (approver_id = ( SELECT app_employee_id() AS app_employee_id)) OR ((leave_type = 'leave'::text) AND ( SELECT app_has_permission('leave.approve'::text) AS app_has_permission)) OR ((leave_type <> 'leave'::text) AND ( SELECT app_has_permission('leave.manage'::text) AS app_has_permission)) OR app_decides_withdrawal(id)));

ALTER POLICY leave_requests_credit_birthday ON leave_requests
    WITH CHECK (((leave_type <> 'leave'::text) AND ( SELECT app_has_permission('leave.manage'::text) AS app_has_permission) AND (employee_id IS DISTINCT FROM ( SELECT app_employee_id() AS app_employee_id))));

ALTER POLICY leave_entries_append ON leave_entries
    WITH CHECK (((created_by = ( SELECT app_user_id() AS app_user_id)) AND (( SELECT app_has_permission('leave.manage'::text) AS app_has_permission) OR (EXISTS ( SELECT 1
   FROM leave_requests r
  WHERE ((r.id = leave_entries.request_id) AND (r.employee_id = leave_entries.employee_id) AND (NOT (r.leave_type_id IS DISTINCT FROM leave_entries.leave_type_id)) AND (r.employee_id IS DISTINCT FROM ( SELECT app_employee_id() AS app_employee_id)) AND (((leave_entries.kind = 'leave_taken'::text) AND (leave_entries.days = (r.unpaid_days - r.days)) AND ((r.approver_id = ( SELECT app_employee_id() AS app_employee_id)) OR ( SELECT app_has_permission('leave.approve'::text) AS app_has_permission))) OR ((leave_entries.kind = 'correction'::text) AND (r.status = 'cancelled'::text) AND (leave_entries.days = (r.days - r.unpaid_days)) AND (leave_entries.reversal_of = r.id) AND (app_decides_withdrawal(r.id) OR ( SELECT app_has_permission('leave.approve'::text) AS app_has_permission))))))))));

ALTER POLICY leave_withdrawals_read ON leave_withdrawals
    USING (((approver_id = ( SELECT app_employee_id() AS app_employee_id)) OR ( SELECT app_has_permission('leave.requests'::text) AS app_has_permission) OR (EXISTS ( SELECT 1
   FROM leave_requests r
  WHERE ((r.id = leave_withdrawals.request_id) AND ((( SELECT app_employee_id() AS app_employee_id) = r.employee_id) OR (( SELECT app_employee_id() AS app_employee_id) = r.approver_id) OR app_manages(r.employee_id)))))));

ALTER POLICY leave_withdrawals_decide ON leave_withdrawals
    USING ((((approver_id = ( SELECT app_employee_id() AS app_employee_id)) OR ( SELECT app_has_permission('leave.approve'::text) AS app_has_permission)) AND (EXISTS ( SELECT 1
   FROM leave_requests r
  WHERE ((r.id = leave_withdrawals.request_id) AND (r.employee_id IS DISTINCT FROM ( SELECT app_employee_id() AS app_employee_id)))))));

ALTER POLICY leave_documents_read ON leave_documents
    USING ((EXISTS ( SELECT 1
   FROM leave_requests r
  WHERE ((r.id = leave_documents.request_id) AND ((r.employee_id = ( SELECT app_employee_id() AS app_employee_id)) OR (r.approver_id = ( SELECT app_employee_id() AS app_employee_id)) OR ( SELECT app_has_permission('leave.requests'::text) AS app_has_permission) OR app_manages(r.employee_id))))));

ALTER POLICY leave_entries_read ON leave_entries
    USING (((employee_id = ( SELECT app_employee_id() AS app_employee_id)) OR ( SELECT app_has_permission('leave.manage'::text) AS app_has_permission) OR ( SELECT app_has_permission('leave.view'::text) AS app_has_permission) OR ( SELECT app_has_permission('leave.approve'::text) AS app_has_permission) OR app_approves_for(employee_id)));

ALTER POLICY onboardings_read ON onboardings
    USING (((id = ( SELECT app_onboarding_id() AS app_onboarding_id)) OR ( SELECT app_has_permission('onboarding.manage'::text) AS app_has_permission) OR ( SELECT app_has_permission('candidates.manage'::text) AS app_has_permission)));

ALTER POLICY onboardings_start ON onboardings
    WITH CHECK (( SELECT app_has_permission('onboarding.manage'::text) AS app_has_permission));

ALTER POLICY onboardings_change ON onboardings
    USING (((id = ( SELECT app_onboarding_id() AS app_onboarding_id)) OR ( SELECT app_has_permission('onboarding.manage'::text) AS app_has_permission) OR ( SELECT app_has_permission('candidates.manage'::text) AS app_has_permission)));

ALTER POLICY stored_files_save ON stored_files
    WITH CHECK (((( SELECT app_onboarding_id() AS app_onboarding_id) IS NOT NULL) OR ( SELECT app_has_permission('onboarding.manage'::text) AS app_has_permission)));

ALTER POLICY ai_tool_calls_read ON ai_tool_calls
    USING (( SELECT app_has_permission('ai.manage'::text) AS app_has_permission));

ALTER POLICY ai_usage_read ON ai_usage
    USING (( SELECT app_has_permission('ai.manage'::text) AS app_has_permission));

DROP POLICY onboarding_answers_read ON onboarding_answers;
DROP POLICY onboarding_answers_add ON onboarding_answers;
DROP POLICY onboarding_answers_change ON onboarding_answers;
CREATE POLICY onboarding_answers_all ON onboarding_answers
    USING (((onboarding_id = ( SELECT app_onboarding_id() AS app_onboarding_id)) OR ( SELECT app_has_permission('onboarding.manage'::text) AS app_has_permission)));

DROP POLICY onboarding_files_read ON onboarding_files;
DROP POLICY onboarding_files_add ON onboarding_files;
DROP POLICY onboarding_files_change ON onboarding_files;
CREATE POLICY onboarding_files_all ON onboarding_files
    USING (((onboarding_id = ( SELECT app_onboarding_id() AS app_onboarding_id)) OR ( SELECT app_has_permission('onboarding.manage'::text) AS app_has_permission)));

CREATE OR REPLACE FUNCTION public.app_leave_access()
 RETURNS TABLE(employee_id uuid, access text, leave_view text, in_my_team boolean)
 LANGUAGE sql
 STABLE SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public', 'pg_temp'
AS $function$
    WITH RECURSIVE viewer AS MATERIALIZED (
        SELECT me.id, me.team_id, app_has_permission('leave.requests') AS is_hr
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
$function$;

CREATE OR REPLACE FUNCTION public.app_leave_days()
 RETURNS TABLE(employee_id uuid, leave_type_id uuid, pending_days numeric, pending_unpaid numeric, unpaid_days numeric)
 LANGUAGE sql
 STABLE SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public', 'pg_temp'
AS $function$
    SELECT r.employee_id, r.leave_type_id,
        COALESCE(SUM(r.days) FILTER (WHERE r.status = 'pending'), 0),
        COALESCE(SUM(r.unpaid_days) FILTER (WHERE r.status = 'pending'), 0),
        COALESCE(SUM(r.unpaid_days) FILTER (WHERE r.status = 'approved'), 0)
    FROM leave_requests AS r
    WHERE r.status IN ('pending', 'approved') AND r.leave_type = 'leave'
        AND (r.employee_id = (SELECT app_employee_id()) OR (SELECT app_has_permission('leave.manage'))
            OR (SELECT app_has_permission('leave.view')))
    GROUP BY r.employee_id, r.leave_type_id
$function$;

DELETE FROM user_permissions WHERE permission_id IN (SELECT id FROM permissions WHERE area IS NOT NULL);
DELETE FROM role_permissions WHERE permission_id IN (SELECT id FROM permissions WHERE area IS NOT NULL);
DELETE FROM permissions WHERE area IS NOT NULL;
ALTER TABLE permissions DROP COLUMN area, DROP COLUMN action, DROP COLUMN needs, DROP COLUMN is_old;
DROP TABLE permission_areas;

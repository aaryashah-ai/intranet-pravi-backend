-- Access by See, Add, Change and Remove. See docs/CRUD_ACCESS_PLAN.md.
-- Only adds: everybody gets the new permissions beside the old ones, which the previous version keeps using.
-- Generated from the policies as they were; the down file holds those word for word.
CREATE TABLE permission_areas (
    key text PRIMARY KEY,
    name text NOT NULL,
    section text NOT NULL,
    position integer NOT NULL UNIQUE
);
ALTER TABLE permissions
    ADD COLUMN area text REFERENCES permission_areas(key) ON DELETE RESTRICT,
    ADD COLUMN action text CHECK (action IN ('read', 'create', 'update', 'delete')),
    ADD COLUMN needs text[] NOT NULL DEFAULT '{}',
    ADD COLUMN is_old boolean NOT NULL DEFAULT false;

INSERT INTO permission_areas (key, name, section, position) VALUES
    ('people', 'People', 'People', 1),
    ('personal_details', 'Personal Details', 'People', 2),
    ('user_roles', 'Roles of People', 'People', 3),
    ('departments', 'Departments and Teams', 'People', 4),
    ('onboarding', 'New Joiners', 'People', 5),
    ('joiner_verification', 'Joiner Verification', 'People', 6),
    ('onboarding_forms', 'Onboarding Form Templates', 'People', 7),
    ('leave_requests', 'Leave Requests of Everyone', 'HRMS', 8),
    ('leave_approvals', 'Leave Approvals', 'HRMS', 9),
    ('leave_balances', 'Leave Balances', 'HRMS', 10),
    ('leave_policy', 'Leave Policy', 'HRMS', 11),
    ('leave_types', 'Leave Types', 'HRMS', 12),
    ('holidays', 'Holidays', 'HRMS', 13),
    ('jobs', 'Jobs', 'ATS', 14),
    ('candidates', 'Candidates', 'ATS', 15),
    ('offers', 'Offers', 'ATS', 16),
    ('review_assignments', 'Review Assignments', 'ATS', 17),
    ('my_reviews', 'My Reviews', 'ATS', 18),
    ('interviews', 'Interviews', 'ATS', 19),
    ('my_interview_feedback', 'My Interview Feedback', 'ATS', 20),
    ('calls', 'Pay and Screening Calls', 'ATS', 21),
    ('confidential_feedback', 'Confidential Feedback', 'ATS', 22),
    ('feedback_forms', 'Feedback Forms', 'ATS', 23),
    ('email_templates', 'Email Templates', 'ATS', 24),
    ('assistant', 'My Assistant', 'Assistant', 25),
    ('assistant_usage', 'Assistant Usage', 'Assistant', 26);

UPDATE permissions SET is_old = true WHERE key = ANY(ARRAY['ai.manage', 'ai.use', 'calls.log', 'candidates.manage', 'departments.manage', 'feedback.confidential', 'forms.edit', 'holidays.manage', 'interviews.schedule', 'interviews.take', 'jobs.manage', 'leave.approve', 'leave.manage', 'leave.requests', 'leave.types', 'leave.view', 'onboarding.manage', 'pay.view', 'people.manage', 'reviews.assign', 'reviews.do', 'templates.edit']::text[]);

INSERT INTO permissions (key, name, area, action, needs) VALUES
    ('people.read', 'See: people', 'people', 'read', ARRAY[]::text[]),
    ('people.create', 'Add: people', 'people', 'create', ARRAY['people.read']::text[]),
    ('people.update', 'Change: people', 'people', 'update', ARRAY['people.read']::text[]),
    ('people.delete', 'Remove: people', 'people', 'delete', ARRAY['people.read']::text[]),
    ('personal_details.read', 'See: personal details', 'personal_details', 'read', ARRAY['people.read']::text[]),
    ('personal_details.update', 'Change: personal details', 'personal_details', 'update', ARRAY['personal_details.read']::text[]),
    ('user_roles.update', 'Change: roles of people', 'user_roles', 'update', ARRAY['people.update']::text[]),
    ('departments.read', 'See: departments and teams', 'departments', 'read', ARRAY[]::text[]),
    ('departments.create', 'Add: departments and teams', 'departments', 'create', ARRAY['departments.read']::text[]),
    ('departments.update', 'Change: departments and teams', 'departments', 'update', ARRAY['departments.read']::text[]),
    ('departments.delete', 'Remove: departments and teams', 'departments', 'delete', ARRAY['departments.read']::text[]),
    ('onboarding.read', 'See: new joiners', 'onboarding', 'read', ARRAY[]::text[]),
    ('onboarding.create', 'Add: new joiners', 'onboarding', 'create', ARRAY['onboarding.read', 'people.create']::text[]),
    ('onboarding.update', 'Change: new joiners', 'onboarding', 'update', ARRAY['onboarding.read']::text[]),
    ('onboarding.delete', 'Remove: new joiners', 'onboarding', 'delete', ARRAY['onboarding.read']::text[]),
    ('joiner_verification.update', 'Change: joiner verification', 'joiner_verification', 'update', ARRAY['onboarding.update', 'people.create']::text[]),
    ('onboarding_forms.read', 'See: onboarding form templates', 'onboarding_forms', 'read', ARRAY[]::text[]),
    ('onboarding_forms.create', 'Add: onboarding form templates', 'onboarding_forms', 'create', ARRAY['onboarding_forms.read']::text[]),
    ('onboarding_forms.update', 'Change: onboarding form templates', 'onboarding_forms', 'update', ARRAY['onboarding_forms.read']::text[]),
    ('onboarding_forms.delete', 'Remove: onboarding form templates', 'onboarding_forms', 'delete', ARRAY['onboarding_forms.read']::text[]),
    ('leave_requests.read', 'See: leave requests of everyone', 'leave_requests', 'read', ARRAY[]::text[]),
    ('leave_approvals.update', 'Change: leave approvals', 'leave_approvals', 'update', ARRAY['leave_requests.read']::text[]),
    ('leave_balances.read', 'See: leave balances', 'leave_balances', 'read', ARRAY[]::text[]),
    ('leave_balances.update', 'Change: leave balances', 'leave_balances', 'update', ARRAY['leave_balances.read']::text[]),
    ('leave_policy.update', 'Change: leave policy', 'leave_policy', 'update', ARRAY[]::text[]),
    ('leave_types.create', 'Add: leave types', 'leave_types', 'create', ARRAY['leave_policy.update', 'leave_balances.update']::text[]),
    ('leave_types.update', 'Change: leave types', 'leave_types', 'update', ARRAY['leave_policy.update']::text[]),
    ('leave_types.delete', 'Remove: leave types', 'leave_types', 'delete', ARRAY['leave_policy.update']::text[]),
    ('holidays.create', 'Add: holidays', 'holidays', 'create', ARRAY[]::text[]),
    ('holidays.update', 'Change: holidays', 'holidays', 'update', ARRAY[]::text[]),
    ('holidays.delete', 'Remove: holidays', 'holidays', 'delete', ARRAY[]::text[]),
    ('jobs.read', 'See: jobs', 'jobs', 'read', ARRAY[]::text[]),
    ('jobs.create', 'Add: jobs', 'jobs', 'create', ARRAY['jobs.read']::text[]),
    ('jobs.update', 'Change: jobs', 'jobs', 'update', ARRAY['jobs.read']::text[]),
    ('jobs.delete', 'Remove: jobs', 'jobs', 'delete', ARRAY['jobs.read']::text[]),
    ('candidates.read', 'See: candidates', 'candidates', 'read', ARRAY[]::text[]),
    ('candidates.create', 'Add: candidates', 'candidates', 'create', ARRAY['candidates.read']::text[]),
    ('candidates.update', 'Change: candidates', 'candidates', 'update', ARRAY['candidates.read']::text[]),
    ('offers.read', 'See: offers', 'offers', 'read', ARRAY['candidates.read']::text[]),
    ('offers.create', 'Add: offers', 'offers', 'create', ARRAY['offers.read', 'candidates.update']::text[]),
    ('offers.update', 'Change: offers', 'offers', 'update', ARRAY['offers.read', 'candidates.update']::text[]),
    ('review_assignments.create', 'Add: review assignments', 'review_assignments', 'create', ARRAY[]::text[]),
    ('my_reviews.update', 'Change: my reviews', 'my_reviews', 'update', ARRAY[]::text[]),
    ('interviews.read', 'See: interviews', 'interviews', 'read', ARRAY[]::text[]),
    ('interviews.create', 'Add: interviews', 'interviews', 'create', ARRAY['interviews.read']::text[]),
    ('interviews.update', 'Change: interviews', 'interviews', 'update', ARRAY['interviews.read']::text[]),
    ('interviews.delete', 'Remove: interviews', 'interviews', 'delete', ARRAY['interviews.read']::text[]),
    ('my_interview_feedback.create', 'Add: my interview feedback', 'my_interview_feedback', 'create', ARRAY[]::text[]),
    ('calls.read', 'See: pay and screening calls', 'calls', 'read', ARRAY[]::text[]),
    ('calls.create', 'Add: pay and screening calls', 'calls', 'create', ARRAY['calls.read']::text[]),
    ('confidential_feedback.read', 'See: confidential feedback', 'confidential_feedback', 'read', ARRAY[]::text[]),
    ('confidential_feedback.update', 'Change: confidential feedback', 'confidential_feedback', 'update', ARRAY['confidential_feedback.read']::text[]),
    ('feedback_forms.read', 'See: feedback forms', 'feedback_forms', 'read', ARRAY[]::text[]),
    ('feedback_forms.update', 'Change: feedback forms', 'feedback_forms', 'update', ARRAY['feedback_forms.read']::text[]),
    ('email_templates.read', 'See: email templates', 'email_templates', 'read', ARRAY[]::text[]),
    ('email_templates.create', 'Add: email templates', 'email_templates', 'create', ARRAY['email_templates.read']::text[]),
    ('email_templates.update', 'Change: email templates', 'email_templates', 'update', ARRAY['email_templates.read']::text[]),
    ('email_templates.delete', 'Remove: email templates', 'email_templates', 'delete', ARRAY['email_templates.read']::text[]),
    ('assistant.create', 'Add: my assistant', 'assistant', 'create', ARRAY[]::text[]),
    ('assistant_usage.read', 'See: assistant usage', 'assistant_usage', 'read', ARRAY[]::text[]);

CREATE TEMPORARY TABLE permission_split (old_key text, new_key text) ON COMMIT DROP;
INSERT INTO permission_split (old_key, new_key) VALUES
    ('people.manage', 'people.read'),
    ('people.manage', 'people.create'),
    ('people.manage', 'people.update'),
    ('people.manage', 'people.delete'),
    ('people.manage', 'user_roles.update'),
    ('people.manage', 'personal_details.read'),
    ('people.manage', 'personal_details.update'),
    ('departments.manage', 'departments.read'),
    ('departments.manage', 'departments.create'),
    ('departments.manage', 'departments.update'),
    ('departments.manage', 'departments.delete'),
    ('onboarding.manage', 'onboarding.read'),
    ('onboarding.manage', 'onboarding.create'),
    ('onboarding.manage', 'onboarding.update'),
    ('onboarding.manage', 'onboarding.delete'),
    ('onboarding.manage', 'joiner_verification.update'),
    ('onboarding.manage', 'onboarding_forms.read'),
    ('onboarding.manage', 'onboarding_forms.create'),
    ('onboarding.manage', 'onboarding_forms.update'),
    ('onboarding.manage', 'onboarding_forms.delete'),
    ('leave.requests', 'leave_requests.read'),
    ('leave.approve', 'leave_approvals.update'),
    ('leave.view', 'leave_balances.read'),
    ('leave.manage', 'leave_balances.read'),
    ('leave.manage', 'leave_balances.update'),
    ('leave.manage', 'leave_policy.update'),
    ('leave.types', 'leave_types.create'),
    ('leave.types', 'leave_types.update'),
    ('leave.types', 'leave_types.delete'),
    ('holidays.manage', 'holidays.create'),
    ('holidays.manage', 'holidays.update'),
    ('holidays.manage', 'holidays.delete'),
    ('jobs.manage', 'jobs.read'),
    ('jobs.manage', 'jobs.create'),
    ('jobs.manage', 'jobs.update'),
    ('jobs.manage', 'jobs.delete'),
    ('candidates.manage', 'candidates.read'),
    ('candidates.manage', 'candidates.create'),
    ('candidates.manage', 'candidates.update'),
    ('candidates.manage', 'offers.read'),
    ('candidates.manage', 'offers.create'),
    ('candidates.manage', 'offers.update'),
    ('reviews.assign', 'review_assignments.create'),
    ('reviews.do', 'my_reviews.update'),
    ('interviews.schedule', 'interviews.read'),
    ('interviews.schedule', 'interviews.create'),
    ('interviews.schedule', 'interviews.update'),
    ('interviews.schedule', 'interviews.delete'),
    ('interviews.take', 'my_interview_feedback.create'),
    ('pay.view', 'calls.read'),
    ('calls.log', 'calls.create'),
    ('feedback.confidential', 'confidential_feedback.read'),
    ('feedback.confidential', 'confidential_feedback.update'),
    ('forms.edit', 'feedback_forms.read'),
    ('forms.edit', 'feedback_forms.update'),
    ('templates.edit', 'email_templates.read'),
    ('templates.edit', 'email_templates.create'),
    ('templates.edit', 'email_templates.update'),
    ('templates.edit', 'email_templates.delete'),
    ('ai.use', 'assistant.create'),
    ('ai.manage', 'assistant_usage.read');

-- The built-in roles keep what they have in this database, which super admins may have changed.
UPDATE permissions AS p SET default_roles = (
    SELECT COALESCE(jsonb_agg(DISTINCT role.value), '[]'::jsonb) FROM permission_split AS s
    JOIN permissions AS o ON o.key = s.old_key CROSS JOIN LATERAL jsonb_array_elements(o.default_roles) AS role
    WHERE s.new_key = p.key)
WHERE NOT p.is_old;

INSERT INTO user_permissions (user_id, permission_id, granted_by, granted_at)
SELECT DISTINCT ON (up.user_id, n.id) up.user_id, n.id, up.granted_by, up.granted_at
FROM user_permissions AS up JOIN permissions AS o ON o.id = up.permission_id
JOIN permission_split AS s ON s.old_key = o.key JOIN permissions AS n ON n.key = s.new_key
ORDER BY up.user_id, n.id, up.granted_at
ON CONFLICT (user_id, permission_id) DO NOTHING;

INSERT INTO role_permissions (role_id, permission_id)
SELECT DISTINCT rp.role_id, n.id
FROM role_permissions AS rp JOIN permissions AS o ON o.id = rp.permission_id
JOIN permission_split AS s ON s.old_key = o.key JOIN permissions AS n ON n.key = s.new_key
ON CONFLICT DO NOTHING;

-- Starting and verifying a new joiner always needed the right to add people too.
UPDATE permissions SET default_roles = (
    SELECT COALESCE(jsonb_agg(value), '[]'::jsonb) FROM jsonb_array_elements_text(permissions.default_roles) AS value
    WHERE (SELECT default_roles FROM permissions WHERE key = 'people.create') ? value)
WHERE key = ANY(ARRAY['joiner_verification.update', 'onboarding.create']::text[]);
DELETE FROM user_permissions AS up USING permissions AS p
WHERE p.id = up.permission_id AND p.key = ANY(ARRAY['joiner_verification.update', 'onboarding.create']::text[]) AND NOT EXISTS (
    SELECT 1 FROM user_permissions AS x JOIN permissions AS c ON c.id = x.permission_id AND c.key = 'people.create'
    WHERE x.user_id = up.user_id);
DELETE FROM role_permissions AS rp USING permissions AS p
WHERE p.id = rp.permission_id AND p.key = ANY(ARRAY['joiner_verification.update', 'onboarding.create']::text[]) AND NOT EXISTS (
    SELECT 1 FROM role_permissions AS x JOIN permissions AS c ON c.id = x.permission_id AND c.key = 'people.create'
    WHERE x.role_id = rp.role_id);

-- The database asks for the same permission as the API.

ALTER POLICY leave_requests_read ON leave_requests
    USING (((employee_id = ( SELECT app_employee_id() AS app_employee_id)) OR (approver_id = ( SELECT app_employee_id() AS app_employee_id)) OR ((SELECT app_has_permission('leave_requests.read'))) OR app_manages(employee_id) OR app_is_leave_cc(id) OR app_decides_withdrawal(id) OR ((leave_type <> 'leave'::text) AND ((SELECT app_has_permission('leave_balances.update'))))));

ALTER POLICY leave_requests_change ON leave_requests
    USING (((employee_id = ( SELECT app_employee_id() AS app_employee_id)) OR (approver_id = ( SELECT app_employee_id() AS app_employee_id)) OR ((leave_type = 'leave'::text) AND ((SELECT app_has_permission('leave_approvals.update')))) OR ((leave_type <> 'leave'::text) AND ((SELECT app_has_permission('leave_balances.update')))) OR app_decides_withdrawal(id)));

ALTER POLICY leave_requests_credit_birthday ON leave_requests
    WITH CHECK (((leave_type <> 'leave'::text) AND ((SELECT app_has_permission('leave_balances.update'))) AND (employee_id IS DISTINCT FROM ( SELECT app_employee_id() AS app_employee_id))));

ALTER POLICY leave_entries_append ON leave_entries
    WITH CHECK (((created_by = ( SELECT app_user_id() AS app_user_id)) AND (((SELECT app_has_permission('leave_balances.update'))) OR (EXISTS ( SELECT 1
   FROM leave_requests r
  WHERE ((r.id = leave_entries.request_id) AND (r.employee_id = leave_entries.employee_id) AND (NOT (r.leave_type_id IS DISTINCT FROM leave_entries.leave_type_id)) AND (r.employee_id IS DISTINCT FROM ( SELECT app_employee_id() AS app_employee_id)) AND (((leave_entries.kind = 'leave_taken'::text) AND (leave_entries.days = (r.unpaid_days - r.days)) AND ((r.approver_id = ( SELECT app_employee_id() AS app_employee_id)) OR ((SELECT app_has_permission('leave_approvals.update'))))) OR ((leave_entries.kind = 'correction'::text) AND (r.status = 'cancelled'::text) AND (leave_entries.days = (r.days - r.unpaid_days)) AND (leave_entries.reversal_of = r.id) AND (app_decides_withdrawal(r.id) OR ((SELECT app_has_permission('leave_approvals.update'))))))))))));

ALTER POLICY leave_withdrawals_read ON leave_withdrawals
    USING (((approver_id = ( SELECT app_employee_id() AS app_employee_id)) OR ((SELECT app_has_permission('leave_requests.read'))) OR (EXISTS ( SELECT 1
   FROM leave_requests r
  WHERE ((r.id = leave_withdrawals.request_id) AND ((( SELECT app_employee_id() AS app_employee_id) = r.employee_id) OR (( SELECT app_employee_id() AS app_employee_id) = r.approver_id) OR app_manages(r.employee_id)))))));

ALTER POLICY leave_withdrawals_decide ON leave_withdrawals
    USING ((((approver_id = ( SELECT app_employee_id() AS app_employee_id)) OR ((SELECT app_has_permission('leave_approvals.update')))) AND (EXISTS ( SELECT 1
   FROM leave_requests r
  WHERE ((r.id = leave_withdrawals.request_id) AND (r.employee_id IS DISTINCT FROM ( SELECT app_employee_id() AS app_employee_id)))))));

ALTER POLICY leave_documents_read ON leave_documents
    USING ((EXISTS ( SELECT 1
   FROM leave_requests r
  WHERE ((r.id = leave_documents.request_id) AND ((r.employee_id = ( SELECT app_employee_id() AS app_employee_id)) OR (r.approver_id = ( SELECT app_employee_id() AS app_employee_id)) OR ((SELECT app_has_permission('leave_requests.read'))) OR app_manages(r.employee_id))))));

ALTER POLICY leave_entries_read ON leave_entries
    USING (((employee_id = ( SELECT app_employee_id() AS app_employee_id)) OR ((SELECT app_has_permission('leave_balances.read'))) OR ((SELECT app_has_permission('leave_balances.read'))) OR ((SELECT app_has_permission('leave_approvals.update'))) OR app_approves_for(employee_id)));

ALTER POLICY onboardings_read ON onboardings
    USING (((id = ( SELECT app_onboarding_id() AS app_onboarding_id)) OR ((SELECT app_has_permission('onboarding.read'))) OR ((SELECT app_has_permission('candidates.read')))));

ALTER POLICY onboardings_start ON onboardings
    WITH CHECK (((SELECT app_has_permission('onboarding.create'))));

ALTER POLICY onboardings_change ON onboardings
    USING (((id = ( SELECT app_onboarding_id() AS app_onboarding_id)) OR ((SELECT app_has_permission('onboarding.create')) OR (SELECT app_has_permission('onboarding.update')) OR (SELECT app_has_permission('onboarding.delete')) OR (SELECT app_has_permission('joiner_verification.update'))) OR ((SELECT app_has_permission('candidates.update')) OR (SELECT app_has_permission('offers.update')))));

ALTER POLICY stored_files_save ON stored_files
    WITH CHECK (((( SELECT app_onboarding_id() AS app_onboarding_id) IS NOT NULL) OR ((SELECT app_has_permission('onboarding.update')))));

ALTER POLICY ai_tool_calls_read ON ai_tool_calls
    USING (((SELECT app_has_permission('assistant_usage.read'))));

ALTER POLICY ai_usage_read ON ai_usage
    USING (((SELECT app_has_permission('assistant_usage.read'))));

DROP POLICY onboarding_answers_all ON onboarding_answers;
CREATE POLICY onboarding_answers_read ON onboarding_answers FOR SELECT USING (((onboarding_id = ( SELECT app_onboarding_id() AS app_onboarding_id)) OR ((SELECT app_has_permission('onboarding.read')))));
CREATE POLICY onboarding_answers_add ON onboarding_answers FOR INSERT WITH CHECK (((onboarding_id = ( SELECT app_onboarding_id() AS app_onboarding_id)) OR ((SELECT app_has_permission('onboarding.create')) OR (SELECT app_has_permission('onboarding.update')))));
CREATE POLICY onboarding_answers_change ON onboarding_answers FOR UPDATE USING (((onboarding_id = ( SELECT app_onboarding_id() AS app_onboarding_id)) OR ((SELECT app_has_permission('onboarding.update')) OR (SELECT app_has_permission('joiner_verification.update')))))
    WITH CHECK (((onboarding_id = ( SELECT app_onboarding_id() AS app_onboarding_id)) OR ((SELECT app_has_permission('onboarding.update')) OR (SELECT app_has_permission('joiner_verification.update')))));

DROP POLICY onboarding_files_all ON onboarding_files;
CREATE POLICY onboarding_files_read ON onboarding_files FOR SELECT USING (((onboarding_id = ( SELECT app_onboarding_id() AS app_onboarding_id)) OR ((SELECT app_has_permission('onboarding.read')))));
CREATE POLICY onboarding_files_add ON onboarding_files FOR INSERT WITH CHECK (((onboarding_id = ( SELECT app_onboarding_id() AS app_onboarding_id)) OR ((SELECT app_has_permission('onboarding.create')) OR (SELECT app_has_permission('onboarding.update')))));
CREATE POLICY onboarding_files_change ON onboarding_files FOR UPDATE USING (((onboarding_id = ( SELECT app_onboarding_id() AS app_onboarding_id)) OR ((SELECT app_has_permission('onboarding.update')) OR (SELECT app_has_permission('joiner_verification.update')))))
    WITH CHECK (((onboarding_id = ( SELECT app_onboarding_id() AS app_onboarding_id)) OR ((SELECT app_has_permission('onboarding.update')) OR (SELECT app_has_permission('joiner_verification.update')))));

CREATE OR REPLACE FUNCTION public.app_leave_access()
 RETURNS TABLE(employee_id uuid, access text, leave_view text, in_my_team boolean)
 LANGUAGE sql
 STABLE SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public', 'pg_temp'
AS $function$
    WITH RECURSIVE viewer AS MATERIALIZED (
        SELECT me.id, me.team_id, app_has_permission('leave_requests.read') AS is_hr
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
        AND (r.employee_id = (SELECT app_employee_id()) OR (SELECT app_has_permission('leave_balances.read'))
            OR (SELECT app_has_permission('leave_balances.read')))
    GROUP BY r.employee_id, r.leave_type_id
$function$;

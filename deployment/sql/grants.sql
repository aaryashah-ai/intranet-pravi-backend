-- Run after EVERY migration, as pravi_migrator. New tables stay unavailable to the app until this runs:
--   psql -v ON_ERROR_STOP=1 -1 -U pravi_migrator -f deployment/sql/grants.sql
-- When a migration adds an append-only table, or one whose rows are deleted, update the lists below.
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC, pravi_app, pravi_jobs;
GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA public TO pravi_app, pravi_jobs;

-- History that must never be edited.
REVOKE UPDATE ON audit_events, leave_entries FROM pravi_app, pravi_jobs;
-- Only the job that changes encryption keys rewrites a leave document.
REVOKE UPDATE ON leave_documents FROM pravi_app;
REVOKE UPDATE ON ai_tool_calls FROM pravi_app, pravi_jobs;
REVOKE INSERT, UPDATE ON django_migrations FROM pravi_app, pravi_jobs;

-- The only tables whose rows the application deletes.
GRANT DELETE ON user_permissions, roles, role_permissions, holidays, interview_rounds, job_feedback_forms, interview_panel, google_login_attempts, django_session
    TO pravi_app, pravi_jobs;
-- People delete their own conversations. The daily job deletes old ones.
GRANT DELETE ON ai_conversations, ai_messages, ai_drafts TO pravi_app, pravi_jobs;
GRANT DELETE ON ai_tool_calls, ai_usage, ai_summaries TO pravi_jobs;
-- Scheduled cleanup. Résumé contents are removed by the cascade from resumes.
GRANT DELETE ON recruitment_bot_tokens, recruitment_rate_buckets, resumes, onboarding_files, stored_files TO pravi_jobs;

REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app_onboarding_id(), app_user_id(), app_employee_id(), app_has_permission(text), app_manages(uuid),
    app_approves_for(uuid), app_is_leave_cc(uuid), app_on_approved_leave(uuid, date),
    app_leave_access(), app_visible_leave(date, date), app_birthdays(date, date),
    app_leave_days(), app_recount_unpaid(uuid), app_is_super_admin(), app_decides_withdrawal(uuid), app_withdrawal_waiting(uuid), app_has_leave_on(uuid, date) TO pravi_app, pravi_jobs;

-- Scheduled jobs act for everyone and have no signed-in user.
DROP POLICY IF EXISTS jobs_all_rows ON leave_requests;
DROP POLICY IF EXISTS jobs_all_rows ON leave_entries;
DROP POLICY IF EXISTS jobs_all_rows ON notifications;
DROP POLICY IF EXISTS jobs_all_rows ON leave_documents;
DROP POLICY IF EXISTS jobs_all_rows ON leave_withdrawals;
DROP POLICY IF EXISTS jobs_all_rows ON onboardings;
DROP POLICY IF EXISTS jobs_all_rows ON onboarding_answers;
DROP POLICY IF EXISTS jobs_all_rows ON onboarding_files;
DROP POLICY IF EXISTS jobs_all_rows ON stored_files;
CREATE POLICY jobs_all_rows ON leave_requests TO pravi_jobs USING (true) WITH CHECK (true);
CREATE POLICY jobs_all_rows ON leave_entries TO pravi_jobs USING (true) WITH CHECK (true);
CREATE POLICY jobs_all_rows ON notifications TO pravi_jobs USING (true) WITH CHECK (true);
CREATE POLICY jobs_all_rows ON leave_documents TO pravi_jobs USING (true) WITH CHECK (true);
CREATE POLICY jobs_all_rows ON leave_withdrawals TO pravi_jobs USING (true) WITH CHECK (true);
CREATE POLICY jobs_all_rows ON onboardings TO pravi_jobs USING (true) WITH CHECK (true);
CREATE POLICY jobs_all_rows ON onboarding_answers TO pravi_jobs USING (true) WITH CHECK (true);
CREATE POLICY jobs_all_rows ON onboarding_files TO pravi_jobs USING (true) WITH CHECK (true);
CREATE POLICY jobs_all_rows ON stored_files TO pravi_jobs USING (true) WITH CHECK (true);
DROP POLICY IF EXISTS jobs_all_rows ON ai_conversations;
CREATE POLICY jobs_all_rows ON ai_conversations TO pravi_jobs USING (true) WITH CHECK (true);
DROP POLICY IF EXISTS jobs_all_rows ON ai_messages;
CREATE POLICY jobs_all_rows ON ai_messages TO pravi_jobs USING (true) WITH CHECK (true);
DROP POLICY IF EXISTS jobs_all_rows ON ai_drafts;
CREATE POLICY jobs_all_rows ON ai_drafts TO pravi_jobs USING (true) WITH CHECK (true);
DROP POLICY IF EXISTS jobs_all_rows ON ai_tool_calls;
CREATE POLICY jobs_all_rows ON ai_tool_calls TO pravi_jobs USING (true) WITH CHECK (true);
DROP POLICY IF EXISTS jobs_all_rows ON ai_usage;
CREATE POLICY jobs_all_rows ON ai_usage TO pravi_jobs USING (true) WITH CHECK (true);

-- Shortlisted people go straight to screening, HR schedules interviews, and jobs know since when they are open.

-- ---------- when a job was opened ----------
-- Empty while the job is a draft. Opening it again after a pause or a closure keeps the first date.
ALTER TABLE jobs ADD COLUMN opened_at timestamptz;
UPDATE jobs SET opened_at = created_at WHERE status <> 'draft';

-- ---------- nobody waits at "shortlisted" any more ----------
-- It stays in the history, as the moment the manager said yes.
INSERT INTO stage_events (application_id, from_stage, to_stage, changed_by, reason, round)
    SELECT a.id, 'shortlisted', 'screening_pending', last.changed_by, NULL, a.round
    FROM applications a JOIN LATERAL (
        SELECT changed_by FROM stage_events WHERE application_id = a.id ORDER BY id DESC LIMIT 1) last ON TRUE
    WHERE a.step = 'shortlisted';
UPDATE applications SET step = 'screening_pending' WHERE step = 'shortlisted';
UPDATE applications SET left_step = 'screening_pending' WHERE left_step = 'shortlisted';

-- ---------- who schedules interviews ----------
-- HR does, like super admins. The migration gives it to HR accounts that exist already.
UPDATE permissions SET default_roles = '["hr", "super_admin"]' WHERE key = 'interviews.schedule';

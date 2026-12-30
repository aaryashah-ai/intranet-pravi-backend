-- Goes back to the ten stages. Offer calls, joining dates and who confirmed an interview are lost,
-- and a super admin gives interview scheduling back to the people who need it.
UPDATE permissions SET default_roles = '["hr", "admin", "super_admin"]' WHERE key = 'interviews.schedule';
DROP TABLE offer_calls;
ALTER TABLE stage_events DROP COLUMN round;

ALTER TABLE applications ADD COLUMN stage text;
UPDATE applications a SET stage = CASE
    WHEN step = 'shortlist_pending' THEN 'in_review'
    WHEN step IN ('shortlisted', 'screening_pending') THEN 'shortlisted'
    WHEN step = 'screened' OR (step = 'schedule_pending' AND round = 1) THEN 'screened'
    WHEN step IN ('schedule_pending', 'scheduled', 'feedback_pending', 'feedback_submitted') THEN 'interviewing'
    WHEN step IN ('call_pending', 'called', 'offer_sent') THEN 'offer'
    WHEN step = 'accepted' THEN CASE WHEN joined_at IS NULL THEN 'offer' ELSE 'hired' END
    WHEN step IN ('offer_rejected', 'did_not_join') THEN 'withdrawn'
    ELSE step END;
ALTER TABLE applications ALTER COLUMN stage SET DEFAULT 'applied';
ALTER TABLE applications ALTER COLUMN stage SET NOT NULL;
ALTER TABLE applications ADD CONSTRAINT applications_stage_check CHECK (stage IN (
    'applied', 'in_review', 'shortlisted', 'screened', 'interviewing', 'offer',
    'hired', 'on_hold', 'rejected', 'withdrawn'
));
ALTER TABLE applications DROP COLUMN step, DROP COLUMN round, DROP COLUMN step_since, DROP COLUMN left_step,
    DROP COLUMN joining_on, DROP COLUMN joined_at;
CREATE INDEX applications_job_stage_idx ON applications (job_id, stage);
CREATE INDEX applications_stage_applied_idx ON applications (stage, applied_at DESC);

UPDATE interview_changes SET action = 'cancelled' WHERE action = 'not_held';
ALTER TABLE interview_changes DROP CONSTRAINT interview_changes_action_check;
ALTER TABLE interview_changes ADD CONSTRAINT interview_changes_action_check
    CHECK (action IN ('scheduled', 'rescheduled', 'cancelled'));
ALTER TABLE interviews DROP COLUMN took_place, DROP COLUMN confirmed_by, DROP COLUMN confirmed_at;
ALTER TABLE jobs DROP COLUMN version_of, DROP COLUMN version_no, DROP COLUMN hr_owner_id;

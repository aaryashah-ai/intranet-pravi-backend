-- One step per candidate, job versions, an HR owner per job, interview outcomes and offer calls.
-- apps/recruitment/steps.py lists the steps and the moves between them.

-- ---------- job versions and HR owner ----------
-- version_of is the first version of the same job. It is empty on the first version itself.
ALTER TABLE jobs ADD COLUMN version_of uuid REFERENCES jobs(id) ON DELETE RESTRICT;
ALTER TABLE jobs ADD COLUMN version_no smallint NOT NULL DEFAULT 1;
ALTER TABLE jobs ADD COLUMN hr_owner_id uuid REFERENCES users(id) ON DELETE RESTRICT;
ALTER TABLE jobs ADD CONSTRAINT jobs_version_number CHECK (version_no > 0 AND (version_of IS NULL) = (version_no = 1));
CREATE UNIQUE INDEX jobs_one_version_number_uq ON jobs (version_of, version_no);
CREATE INDEX jobs_hr_owner_idx ON jobs (hr_owner_id);
UPDATE jobs j SET hr_owner_id = u.id FROM users u WHERE u.id = j.created_by AND u.role = 'hr';

-- ---------- interview outcome ----------
ALTER TABLE interviews ADD COLUMN took_place boolean;
ALTER TABLE interviews ADD COLUMN confirmed_by uuid REFERENCES users(id) ON DELETE RESTRICT;
ALTER TABLE interviews ADD COLUMN confirmed_at timestamptz;
ALTER TABLE interviews ADD CONSTRAINT interviews_outcome_fields CHECK (
    (took_place IS NULL) = (confirmed_at IS NULL) AND (took_place IS NULL) = (confirmed_by IS NULL)
);
CREATE INDEX interviews_confirmed_by_idx ON interviews (confirmed_by);
UPDATE interviews i SET took_place = true, confirmed_by = e.user_id, confirmed_at = f.submitted_at
    FROM feedback f JOIN employees e ON e.id = f.submitted_by WHERE f.interview_id = i.id;
ALTER TABLE interview_changes DROP CONSTRAINT interview_changes_action_check;
ALTER TABLE interview_changes ADD CONSTRAINT interview_changes_action_check
    CHECK (action IN ('scheduled', 'rescheduled', 'cancelled', 'not_held'));

-- ---------- steps ----------
ALTER TABLE applications ADD COLUMN step text;
ALTER TABLE applications ADD COLUMN round smallint;
ALTER TABLE applications ADD COLUMN step_since timestamptz;
ALTER TABLE applications ADD COLUMN left_step text;
ALTER TABLE applications ADD COLUMN joining_on date;
ALTER TABLE applications ADD COLUMN joined_at timestamptz;

WITH last_round AS (
    SELECT DISTINCT ON (i.application_id) i.application_id, i.round, i.ends_at,
        NOT i.feedback_required OR f.id IS NOT NULL OR s.decided_at IS NOT NULL AS done,
        COALESCE(f.submitted_at, s.decided_at, i.ends_at) AS done_at
    FROM interviews i LEFT JOIN feedback f ON f.interview_id = i.id
    LEFT JOIN LATERAL (SELECT decided_at FROM feedback_skips
        WHERE interview_id = i.id AND status IN ('approved', 'excused') ORDER BY decided_at LIMIT 1) s ON TRUE
    WHERE i.status = 'scheduled' ORDER BY i.application_id, i.round DESC
), last_event AS (
    SELECT DISTINCT ON (application_id) application_id, from_stage, changed_at
    FROM stage_events ORDER BY application_id, id DESC
), old AS (
    SELECT a.id, a.stage, a.applied_at, r.round, r.ends_at, r.done, r.done_at, e.from_stage, e.changed_at,
        -- The step somebody was at before they were rejected, withdrew or were put on hold.
        CASE WHEN e.from_stage = 'in_review' THEN 'shortlist_pending'
            WHEN e.from_stage = 'shortlisted' THEN 'screening_pending'
            WHEN e.from_stage = 'screened' THEN 'schedule_pending'
            WHEN e.from_stage = 'interviewing' THEN CASE WHEN r.round IS NULL THEN 'schedule_pending'
                WHEN r.done AND r.ends_at <= now() THEN 'feedback_submitted' ELSE 'scheduled' END
            WHEN e.from_stage = 'offer' THEN 'call_pending'
            WHEN e.from_stage = 'on_hold' AND r.round IS NOT NULL THEN 'on_hold'
            ELSE 'applied' END AS before
    FROM applications a LEFT JOIN last_round r ON r.application_id = a.id
    LEFT JOIN last_event e ON e.application_id = a.id
), new AS (
    SELECT id, round, ends_at, done, done_at, changed_at, applied_at, before,
        CASE stage
            WHEN 'applied' THEN 'applied'
            WHEN 'in_review' THEN 'shortlist_pending'
            -- "Shortlisted" used to mean "to be called" and "screened" meant "to be scheduled".
            WHEN 'shortlisted' THEN 'screening_pending'
            WHEN 'screened' THEN 'schedule_pending'
            WHEN 'interviewing' THEN CASE WHEN round IS NULL THEN 'schedule_pending'
                WHEN done AND ends_at <= now() THEN 'feedback_submitted' ELSE 'scheduled' END
            WHEN 'offer' THEN 'call_pending'
            WHEN 'hired' THEN 'accepted'
            -- A review that was withdrawn by the hold needs a reviewer again.
            WHEN 'on_hold' THEN CASE WHEN round IS NOT NULL THEN 'on_hold'
                WHEN before = 'shortlist_pending' THEN 'applied'
                WHEN before = 'call_pending' THEN 'schedule_pending' ELSE before END
            WHEN 'withdrawn' THEN CASE WHEN before = 'call_pending' THEN 'offer_rejected' ELSE 'withdrawn' END
            ELSE 'rejected'
        END AS step
    FROM old
)
UPDATE applications a SET step = new.step,
    left_step = CASE WHEN new.step IN ('rejected', 'withdrawn') THEN new.before END,
    round = COALESCE(new.round, CASE WHEN 'schedule_pending' IN (new.step,
        CASE WHEN new.step IN ('rejected', 'withdrawn') THEN new.before END) THEN 1 END),
    step_since = CASE WHEN new.step = 'feedback_submitted' THEN new.done_at ELSE COALESCE(new.changed_at, new.applied_at) END,
    joined_at = CASE WHEN new.step = 'accepted' THEN COALESCE(new.changed_at, new.applied_at) END
FROM new WHERE new.id = a.id;

ALTER TABLE applications ALTER COLUMN step SET DEFAULT 'applied';
ALTER TABLE applications ALTER COLUMN step SET NOT NULL;
ALTER TABLE applications ALTER COLUMN step_since SET DEFAULT now();
ALTER TABLE applications ALTER COLUMN step_since SET NOT NULL;
-- "Conducted" is never stored: it is a scheduled interview whose end time has passed.
ALTER TABLE applications ADD CONSTRAINT applications_step_check CHECK (step IN (
    'applied', 'shortlist_pending', 'shortlisted', 'screening_pending', 'screened',
    'schedule_pending', 'scheduled', 'feedback_pending', 'feedback_submitted',
    'call_pending', 'called', 'offer_sent', 'on_hold',
    'accepted', 'offer_rejected', 'did_not_join', 'rejected', 'withdrawn'
));
ALTER TABLE applications ADD CONSTRAINT applications_round_check CHECK (
    (round IS NULL OR round BETWEEN 1 AND 6)
    AND (round IS NOT NULL OR step NOT IN ('schedule_pending', 'scheduled', 'feedback_pending', 'feedback_submitted'))
);
ALTER TABLE applications ADD CONSTRAINT applications_left_step_check
    CHECK ((step IN ('rejected', 'withdrawn')) = (left_step IS NOT NULL));
ALTER TABLE applications ADD CONSTRAINT applications_joined_check CHECK (joined_at IS NULL OR step = 'accepted');
-- The indexes on stage go with the column.
ALTER TABLE applications DROP COLUMN stage;
CREATE INDEX applications_job_step_idx ON applications (job_id, step);
CREATE INDEX applications_step_since_idx ON applications (step, step_since);
-- Older rows keep the stage names of their time.
ALTER TABLE stage_events ADD COLUMN round smallint;

-- ---------- offer calls ----------
CREATE TABLE offer_calls (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    application_id uuid NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    called_by uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    called_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    outcome text NOT NULL CHECK (outcome IN ('communicated', 'no_answer', 'declined'))
);
CREATE INDEX offer_calls_application_idx ON offer_calls (application_id, called_at DESC);
CREATE INDEX offer_calls_called_by_idx ON offer_calls (called_by);

-- ---------- who schedules interviews ----------
-- Super admins schedule, and give the power to others. The migration takes it from accounts that had it by default.
UPDATE permissions SET default_roles = '["super_admin"]' WHERE key = 'interviews.schedule';

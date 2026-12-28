ALTER TABLE interviews ADD COLUMN form_snapshot jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(form_snapshot)='array');
ALTER TABLE interviews ADD COLUMN feedback_required boolean NOT NULL DEFAULT true;
ALTER TABLE interviews ADD COLUMN revision integer NOT NULL DEFAULT 1 CHECK (revision>0);
ALTER TABLE interviews ADD COLUMN integration_status text NOT NULL DEFAULT 'pending' CHECK (integration_status IN ('pending','synced','failed'));
ALTER TABLE feedback_skips ADD COLUMN decision_reason text;
CREATE TABLE interview_changes (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 interview_id uuid NOT NULL REFERENCES interviews(id) ON DELETE CASCADE,
 actor_id uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
 action text NOT NULL CHECK (action IN ('scheduled','rescheduled','cancelled')),
 reason text, old_starts_at timestamptz, old_ends_at timestamptz,
 starts_at timestamptz NOT NULL, ends_at timestamptz NOT NULL,
 revision integer NOT NULL, changed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(interview_id,revision)
);
CREATE TABLE feedback_questions_extra (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 feedback_id uuid NOT NULL REFERENCES feedback(id) ON DELETE CASCADE,
 question jsonb NOT NULL CHECK (jsonb_typeof(question)='object'),
 requested_by uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
 requested_at timestamptz NOT NULL DEFAULT now(),
 answered_by uuid REFERENCES employees(id) ON DELETE RESTRICT,
 answer jsonb, answered_at timestamptz,
 CHECK ((answered_by IS NULL AND answered_at IS NULL AND answer IS NULL) OR
        (answered_by IS NOT NULL AND answered_at IS NOT NULL AND answer IS NOT NULL))
);
CREATE INDEX feedback_questions_extra_feedback_idx ON feedback_questions_extra(feedback_id);
-- Existing installations may have enabled the contradictory automatic skip setting.
UPDATE settings SET skip_needs_approval=true;

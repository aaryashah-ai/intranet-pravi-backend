-- A job can have its own questions for a round. A round without a row here uses the standard form in interview_rounds.
CREATE TABLE job_feedback_forms (
    job_id uuid NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    position smallint NOT NULL CHECK (position BETWEEN 1 AND 6),
    questions jsonb NOT NULL CHECK (jsonb_typeof(questions) = 'array'),
    updated_by uuid NOT NULL REFERENCES users(id),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (job_id, position)
);
CREATE INDEX job_feedback_forms_updated_by_idx ON job_feedback_forms (updated_by);

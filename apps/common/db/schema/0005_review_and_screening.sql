-- Automatic assignment is a system action, never attributed to a staff member.
ALTER TABLE reviews ALTER COLUMN assigned_by DROP NOT NULL;
-- Sequence ordering remains correct for multiple moves within one DB transaction.
ALTER TABLE application_job_moves ADD COLUMN sequence bigint;
WITH ordered AS (
    SELECT id,row_number() OVER (ORDER BY moved_at,id) AS number FROM application_job_moves
)
UPDATE application_job_moves moves SET sequence=ordered.number FROM ordered WHERE ordered.id=moves.id;
ALTER TABLE application_job_moves ALTER COLUMN sequence SET NOT NULL;
ALTER TABLE application_job_moves ALTER COLUMN sequence ADD GENERATED ALWAYS AS IDENTITY;
SELECT setval(pg_get_serial_sequence('application_job_moves','sequence'),
              COALESCE((SELECT MAX(sequence) FROM application_job_moves),0)+1,false);
ALTER TABLE application_job_moves ADD CONSTRAINT application_job_moves_sequence_key UNIQUE(sequence);
CREATE INDEX application_job_moves_sequence_idx ON application_job_moves(application_id,sequence);
-- These rows contain identifiers and numeric outcomes only, never candidate/call content.
CREATE TABLE recruitment_commands (
    actor_id uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    operation text NOT NULL,
    request_id uuid NOT NULL,
    payload_hash text NOT NULL,
    application_id uuid REFERENCES applications(id) ON DELETE CASCADE,
    result jsonb NOT NULL CHECK (jsonb_typeof(result) = 'object'),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (actor_id, operation, request_id)
);
CREATE INDEX recruitment_commands_application_idx ON recruitment_commands(application_id);
ALTER TABLE notifications ADD COLUMN dedupe_key text UNIQUE;
CREATE INDEX screening_calls_application_latest_idx ON screening_calls(application_id, called_at DESC, id);

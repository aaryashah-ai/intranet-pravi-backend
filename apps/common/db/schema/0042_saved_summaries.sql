-- Summaries by the assistant, kept so the same resume or feedback is not sent to the AI a second time.
CREATE TABLE ai_summaries (
    id uuid PRIMARY KEY,
    application_id uuid NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    kind text NOT NULL CHECK (kind IN ('candidate', 'round', 'rounds', 'prepare')),
    -- Stands for exactly what was sent. Somebody who may read less gets another one, and so does changed feedback.
    source_hmac text NOT NULL,
    body_enc text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (application_id, kind, source_hmac)
);

-- Anonymous applicants have no staff identity. Never impersonate the job creator.
ALTER TABLE audit_events ALTER COLUMN actor_id DROP NOT NULL;
ALTER TABLE stage_events ALTER COLUMN changed_by DROP NOT NULL;
-- Private binaries share the application transaction and are never served as media.
CREATE TABLE resume_contents (
    resume_id uuid PRIMARY KEY REFERENCES resumes(id) ON DELETE CASCADE,
    content bytea NOT NULL CHECK (octet_length(content) BETWEEN 1 AND 5242880)
);
CREATE TABLE recruitment_consent_notices (
    version text PRIMARY KEY,
    notice_text text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE application_consents (
    application_id uuid PRIMARY KEY REFERENCES applications(id) ON DELETE CASCADE,
    accepted_at timestamptz NOT NULL,
    notice_version text NOT NULL REFERENCES recruitment_consent_notices(version)
        CHECK (length(btrim(notice_version)) > 0)
);
CREATE TABLE recruitment_rate_buckets (
    key_hash text NOT NULL,
    window_start timestamptz NOT NULL,
    attempts integer NOT NULL CHECK (attempts > 0),
    PRIMARY KEY (key_hash, window_start)
);
CREATE INDEX recruitment_rate_expiry_idx ON recruitment_rate_buckets (window_start);
CREATE TABLE recruitment_bot_tokens (
    token_hash text PRIMARY KEY,
    expires_at timestamptz NOT NULL
);
CREATE INDEX recruitment_bot_expiry_idx ON recruitment_bot_tokens (expires_at);

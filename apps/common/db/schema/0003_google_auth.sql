CREATE TABLE google_identities (
    user_id uuid PRIMARY KEY REFERENCES users(id) ON DELETE RESTRICT,
    subject text NOT NULL UNIQUE CHECK (length(subject) BETWEEN 1 AND 255),
    hosted_domain text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE google_login_attempts (
    state_hash text PRIMARY KEY,
    binding_hash text NOT NULL,
    nonce text NOT NULL,
    code_verifier text NOT NULL,
    expires_at timestamptz NOT NULL DEFAULT now() + interval '10 minutes'
);
CREATE INDEX google_login_attempts_expiry_idx ON google_login_attempts (expires_at);

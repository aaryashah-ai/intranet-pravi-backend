-- Sign-in with Microsoft, beside Google. subject is the "oid" of the person in the company's Microsoft tenant. It never
-- changes, unlike their address. Login attempts of both providers share google_login_attempts.
CREATE TABLE microsoft_identities (
    user_id uuid PRIMARY KEY REFERENCES users(id) ON DELETE RESTRICT,
    subject text NOT NULL UNIQUE CHECK (length(subject) BETWEEN 1 AND 255),
    tenant_id text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- Encrypted values live beside the original columns. Ciphertext cannot be stored in date or integer columns.
-- New writes fill only the encrypted columns; encrypt_existing_pii converts and clears older rows.
ALTER TABLE employees
    ADD COLUMN phone_enc text, ADD COLUMN personal_email_enc text, ADD COLUMN date_of_birth_enc text,
    ADD COLUMN address_enc text, ADD COLUMN emergency_contact_name_enc text,
    ADD COLUMN emergency_contact_phone_enc text, ADD COLUMN personal_email_hmac text;
CREATE INDEX employees_personal_email_hmac_idx ON employees (personal_email_hmac);

ALTER TABLE candidates ALTER COLUMN email DROP NOT NULL;
ALTER TABLE candidates
    ADD COLUMN email_enc text, ADD COLUMN phone_enc text, ADD COLUMN email_hmac text,
    ADD COLUMN anonymized_at timestamptz;
ALTER TABLE candidates ADD CONSTRAINT candidates_email_present CHECK (
    anonymized_at IS NOT NULL OR email IS NOT NULL OR (email_enc IS NOT NULL AND email_hmac IS NOT NULL)
);
CREATE UNIQUE INDEX candidates_email_hmac_uq ON candidates (email_hmac);

ALTER TABLE screening_calls
    ADD COLUMN current_pay_enc text, ADD COLUMN expected_pay_enc text, ADD COLUMN notes_enc text,
    ADD COLUMN other_offers_enc text, ADD COLUMN reason_for_moving_enc text;

-- SHA-256 of the original file, taken before encryption.
ALTER TABLE resumes ADD COLUMN content_sha256 char(64) CHECK (content_sha256 ~ '^[0-9a-f]{64}$');
-- Nothing writes employee documents yet. The upload feature must fill this in.
ALTER TABLE employee_documents ADD COLUMN content_sha256 char(64) CHECK (content_sha256 ~ '^[0-9a-f]{64}$');
UPDATE resumes SET content_sha256 = encode(sha256(rc.content), 'hex')
    FROM resume_contents rc WHERE rc.resume_id = resumes.id;
CREATE INDEX resumes_content_sha256_idx ON resumes (content_sha256);

ALTER TABLE resume_contents ALTER COLUMN content DROP NOT NULL;
ALTER TABLE resume_contents ADD COLUMN content_enc bytea;
ALTER TABLE resume_contents ADD CONSTRAINT resume_contents_one_copy CHECK ((content IS NULL) <> (content_enc IS NULL));

-- Existing audit rows cannot be updated. The first chained event records a digest of them instead.
ALTER TABLE audit_events
    ADD COLUMN chain_seq bigint UNIQUE CHECK (chain_seq > 0), ADD COLUMN prev_hash text,
    ADD COLUMN event_hash text, ADD COLUMN hash_key_version text,
    ADD CONSTRAINT audit_events_chain_fields CHECK (
        num_nulls(chain_seq, prev_hash, event_hash, hash_key_version) IN (0, 4)
    );

ALTER TABLE email_outbox ADD COLUMN redacted_at timestamptz;
CREATE INDEX email_outbox_retention_idx ON email_outbox (created_at)
    WHERE redacted_at IS NULL AND status IN ('sent', 'failed');

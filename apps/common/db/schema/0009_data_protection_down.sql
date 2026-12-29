-- Reversing would destroy the only copy of encrypted data, so refuse once any exists.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM employees WHERE num_nonnulls(phone_enc, personal_email_enc, date_of_birth_enc, address_enc,
                   emergency_contact_name_enc, emergency_contact_phone_enc) > 0)
        OR EXISTS (SELECT 1 FROM candidates WHERE num_nonnulls(email_enc, phone_enc, anonymized_at) > 0)
        OR EXISTS (SELECT 1 FROM screening_calls WHERE num_nonnulls(current_pay_enc, expected_pay_enc, notes_enc,
                   other_offers_enc, reason_for_moving_enc) > 0)
        OR EXISTS (SELECT 1 FROM resume_contents WHERE content_enc IS NOT NULL)
        OR EXISTS (SELECT 1 FROM audit_events WHERE chain_seq IS NOT NULL)
    THEN
        RAISE EXCEPTION 'Encrypted or audit-chained data exists; reversing 0009 would destroy it';
    END IF;
END $$;
DROP INDEX email_outbox_retention_idx;
ALTER TABLE email_outbox DROP COLUMN redacted_at;
ALTER TABLE audit_events DROP CONSTRAINT audit_events_chain_fields, DROP COLUMN hash_key_version,
    DROP COLUMN event_hash, DROP COLUMN prev_hash, DROP COLUMN chain_seq;
ALTER TABLE resume_contents DROP CONSTRAINT resume_contents_one_copy, DROP COLUMN content_enc;
ALTER TABLE resume_contents ALTER COLUMN content SET NOT NULL;
ALTER TABLE employee_documents DROP COLUMN content_sha256;
ALTER TABLE resumes DROP COLUMN content_sha256;
ALTER TABLE screening_calls DROP COLUMN reason_for_moving_enc, DROP COLUMN other_offers_enc, DROP COLUMN notes_enc,
    DROP COLUMN expected_pay_enc, DROP COLUMN current_pay_enc;
ALTER TABLE candidates DROP CONSTRAINT candidates_email_present;
ALTER TABLE candidates DROP COLUMN anonymized_at, DROP COLUMN email_hmac, DROP COLUMN phone_enc, DROP COLUMN email_enc;
ALTER TABLE candidates ALTER COLUMN email SET NOT NULL;
ALTER TABLE employees DROP COLUMN personal_email_hmac, DROP COLUMN emergency_contact_phone_enc,
    DROP COLUMN emergency_contact_name_enc, DROP COLUMN address_enc, DROP COLUMN date_of_birth_enc,
    DROP COLUMN personal_email_enc, DROP COLUMN phone_enc;

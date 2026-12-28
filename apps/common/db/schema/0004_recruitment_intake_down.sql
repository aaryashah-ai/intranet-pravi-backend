DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM audit_events WHERE actor_id IS NULL)
       OR EXISTS (SELECT 1 FROM stage_events WHERE changed_by IS NULL) THEN
        RAISE EXCEPTION 'Anonymous history exists; rollback requires a data migration';
    END IF;
END $$;
DROP TABLE recruitment_bot_tokens;
DROP TABLE recruitment_rate_buckets;
DROP TABLE application_consents;
DROP TABLE recruitment_consent_notices;
DROP TABLE resume_contents;
ALTER TABLE stage_events ALTER COLUMN changed_by SET NOT NULL;
ALTER TABLE audit_events ALTER COLUMN actor_id SET NOT NULL;

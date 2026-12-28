DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM reviews WHERE assigned_by IS NULL) THEN
        RAISE EXCEPTION 'Automatic assignments exist; rollback requires a forward data migration';
    END IF;
END $$;
DROP INDEX screening_calls_application_latest_idx;
DROP INDEX application_job_moves_sequence_idx;
ALTER TABLE application_job_moves DROP COLUMN sequence;
ALTER TABLE notifications DROP COLUMN dedupe_key;
DROP TABLE recruitment_commands;
ALTER TABLE reviews ALTER COLUMN assigned_by SET NOT NULL;

DELETE FROM email_templates WHERE updated_by IS NULL;
ALTER TABLE email_templates ALTER COLUMN updated_by SET NOT NULL;

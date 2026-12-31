ALTER TABLE settings ALTER COLUMN reminder_time SET DEFAULT '09:00';
ALTER TABLE interviews DROP COLUMN told, DROP COLUMN told_starts_at, DROP COLUMN told_ends_at;
ALTER TABLE email_outbox DROP COLUMN body_html, DROP COLUMN reply_to, DROP COLUMN expires_at, DROP COLUMN interview_id,
    DROP COLUMN interview_revision, DROP COLUMN recipient_id, DROP COLUMN mail_kind;
UPDATE email_outbox SET template_id = NULL WHERE template_id IN (SELECT id FROM email_templates WHERE key LIKE 'auto\_%');
DELETE FROM email_templates WHERE key LIKE 'auto\_%';
ALTER TABLE email_templates DROP COLUMN html;

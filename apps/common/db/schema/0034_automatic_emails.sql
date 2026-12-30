-- Automatic interview and feedback emails, with wording and design that can be edited.

-- Only for automatic emails (keys starting with "auto_"). Empty means the design that ships with the system.
ALTER TABLE email_templates ADD COLUMN html text;

ALTER TABLE email_outbox
    ADD COLUMN body_html text,
    ADD COLUMN reply_to text,
    -- An invitation is no use once the interview has started.
    ADD COLUMN expires_at timestamptz,
    ADD COLUMN interview_id uuid REFERENCES interviews(id) ON DELETE CASCADE,
    ADD COLUMN interview_revision integer,
    -- Empty for the candidate, who has no account.
    ADD COLUMN recipient_id uuid REFERENCES users(id) ON DELETE RESTRICT,
    ADD COLUMN mail_kind text CHECK (mail_kind IN ('scheduled', 'rescheduled', 'cancelled'));
CREATE INDEX email_outbox_interview_idx ON email_outbox (interview_id) WHERE interview_id IS NOT NULL;
CREATE INDEX email_outbox_recipient_idx ON email_outbox (recipient_id) WHERE recipient_id IS NOT NULL;

-- Who knows about the booking ("candidate" or a user ID, and whether as candidate, interviewer or hr) and the time they
-- were told. It decides whether somebody
-- reads "scheduled", "rescheduled" or "cancelled" next.
ALTER TABLE interviews
    ADD COLUMN told jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(told) = 'object'),
    ADD COLUMN told_starts_at timestamptz,
    ADD COLUMN told_ends_at timestamptz;
-- Google already invited the guests of these.
UPDATE interviews i SET told_starts_at = i.starts_at, told_ends_at = i.ends_at,
    told = jsonb_build_object('candidate', 'candidate', i.scheduled_by::text, 'hr') || (
        SELECT COALESCE(jsonb_object_agg(e.user_id::text, 'interviewer'), '{}'::jsonb)
        FROM interview_panel p JOIN employees e ON e.id = p.interviewer_id WHERE p.interview_id = i.id)
WHERE i.status = 'scheduled' AND i.integration_status = 'synced';

-- Feedback reminders go out at 10:00, unless somebody chose another time.
ALTER TABLE settings ALTER COLUMN reminder_time SET DEFAULT '10:00';
UPDATE settings SET reminder_time = '10:00' WHERE reminder_time = '09:00';

-- When the super admin and the admins were told that feedback is missing for 48 hours. An interview that is moved
-- afterwards counts again, because it then ends later than this.
ALTER TABLE interviews ADD COLUMN feedback_alerted_at timestamptz;

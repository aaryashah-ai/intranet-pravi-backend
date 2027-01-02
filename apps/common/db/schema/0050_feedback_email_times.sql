-- How many hours after an interview each is told that its feedback is missing. No number sends nothing.
ALTER TABLE settings
    ADD COLUMN feedback_manager_hours integer DEFAULT 12 CHECK (feedback_manager_hours BETWEEN 1 AND 720),
    ADD COLUMN feedback_hr_hours integer CHECK (feedback_hr_hours BETWEEN 1 AND 720),
    ADD COLUMN feedback_admin_hours integer DEFAULT 24 CHECK (feedback_admin_hours BETWEEN 1 AND 720);
-- Each is told once. feedback_alerted_at stays the time the super admin and the admins were told.
ALTER TABLE interviews ADD COLUMN manager_alerted_at timestamptz, ADD COLUMN hr_alerted_at timestamptz;

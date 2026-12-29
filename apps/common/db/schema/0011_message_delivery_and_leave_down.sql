DROP POLICY leave_requests_reassign ON leave_requests;
DROP POLICY leave_requests_reassign_read ON leave_requests;
ALTER TABLE leave_entries DROP COLUMN reversal_of;
DROP INDEX email_outbox_due_idx;
ALTER TABLE email_outbox DROP COLUMN lease_until, DROP COLUMN next_attempt_at;

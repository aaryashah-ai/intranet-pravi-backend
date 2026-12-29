-- Delivery state for Google Calendar/Meet/Zoom provisioning. The booking itself never depends on it.
ALTER TABLE interviews ADD COLUMN sync_attempts integer NOT NULL DEFAULT 0 CHECK (sync_attempts>=0);
ALTER TABLE interviews ADD COLUMN next_sync_at timestamptz NOT NULL DEFAULT now();
-- Fixed error codes only, never provider response text.
ALTER TABLE interviews ADD COLUMN sync_error text;
-- One worker at a time per interview. Rescheduling resets retries but never releases another worker's lease.
ALTER TABLE interviews ADD COLUMN sync_lease_until timestamptz;
CREATE INDEX interviews_sync_pending_idx ON interviews(next_sync_at) WHERE integration_status='pending';

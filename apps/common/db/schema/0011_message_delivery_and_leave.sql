-- Message delivery: when to try next, and which worker is sending now.
ALTER TABLE email_outbox ADD COLUMN next_attempt_at timestamptz NOT NULL DEFAULT now(), ADD COLUMN lease_until timestamptz;
CREATE INDEX email_outbox_due_idx ON email_outbox (next_attempt_at) WHERE status = 'queued';

-- One refund per cancelled request, separate from any other correction linked to it.
ALTER TABLE leave_entries ADD COLUMN reversal_of uuid REFERENCES leave_requests(id) ON DELETE RESTRICT;
CREATE UNIQUE INDEX leave_entries_reversal_of_uq ON leave_entries (reversal_of);

-- People admins change managers without having leave access. This opens only pending requests, and only
-- while apps/hrms/services/reassignment.py is moving them to the new approver.
CREATE POLICY leave_requests_reassign_read ON leave_requests FOR SELECT
    USING (status = 'pending' AND current_setting('app.leave_reassignment', true) = 'on');
CREATE POLICY leave_requests_reassign ON leave_requests FOR UPDATE
    USING (status = 'pending' AND current_setting('app.leave_reassignment', true) = 'on');

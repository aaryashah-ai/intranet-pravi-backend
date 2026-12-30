-- After the screening call HR asks one person to approve the candidate before the first interview is booked.
CREATE TABLE interview_approvals (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    application_id uuid NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    approver_id uuid NOT NULL REFERENCES employees(id) ON DELETE RESTRICT,
    asked_by uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    asked_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'declined', 'withdrawn')),
    reason text,
    decided_at timestamptz,
    CONSTRAINT interview_approvals_decision CHECK ((status IN ('approved', 'declined')) = (decided_at IS NOT NULL))
);
CREATE UNIQUE INDEX interview_approvals_one_pending_uq ON interview_approvals (application_id) WHERE status = 'pending';
CREATE INDEX interview_approvals_application_idx ON interview_approvals (application_id, asked_at DESC);
CREATE INDEX interview_approvals_approver_idx ON interview_approvals (approver_id, status);
CREATE INDEX interview_approvals_asked_by_idx ON interview_approvals (asked_by);

ALTER TABLE applications DROP CONSTRAINT applications_step_check;
ALTER TABLE applications ADD CONSTRAINT applications_step_check CHECK (step IN (
    'applied', 'shortlist_pending', 'shortlisted', 'screening_pending', 'screened', 'approval_pending',
    'schedule_pending', 'scheduled', 'feedback_pending', 'feedback_submitted',
    'call_pending', 'called', 'offer_sent', 'on_hold',
    'accepted', 'offer_rejected', 'did_not_join', 'rejected', 'withdrawn'
));

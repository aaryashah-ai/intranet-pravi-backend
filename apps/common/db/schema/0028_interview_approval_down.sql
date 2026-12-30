-- Whoever waits for an approval is screened again. Who approved whom is lost.
UPDATE applications SET step = 'screened' WHERE step = 'approval_pending';
UPDATE applications SET left_step = 'screened' WHERE left_step = 'approval_pending';
ALTER TABLE applications DROP CONSTRAINT applications_step_check;
ALTER TABLE applications ADD CONSTRAINT applications_step_check CHECK (step IN (
    'applied', 'shortlist_pending', 'shortlisted', 'screening_pending', 'screened',
    'schedule_pending', 'scheduled', 'feedback_pending', 'feedback_submitted',
    'call_pending', 'called', 'offer_sent', 'on_hold',
    'accepted', 'offer_rejected', 'did_not_join', 'rejected', 'withdrawn'
));
DROP TABLE interview_approvals;

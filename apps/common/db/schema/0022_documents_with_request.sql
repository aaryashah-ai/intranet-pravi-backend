-- Documents are part of the application: nobody adds one after the request was sent.
-- requested_at is now() when the row is made, and now() stays the same until the transaction ends. So this allows
-- documents only in the transaction that sends the request. Documents added before this rule stay.
ALTER POLICY leave_documents_add ON leave_documents WITH CHECK (
    uploaded_by = (SELECT app_user_id()) AND EXISTS (
        SELECT 1 FROM leave_requests AS r WHERE r.id = leave_documents.request_id
            AND r.employee_id = (SELECT app_employee_id()) AND r.leave_type = 'leave' AND r.status = 'pending'
            AND r.requested_at = now())
);

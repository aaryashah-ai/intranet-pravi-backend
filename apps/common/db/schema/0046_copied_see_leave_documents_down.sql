ALTER POLICY leave_documents_read ON leave_documents USING (EXISTS (
    SELECT 1 FROM leave_requests AS r WHERE r.id = leave_documents.request_id AND (
        r.employee_id = (SELECT app_employee_id()) OR r.approver_id = (SELECT app_employee_id())
        OR (SELECT app_has_permission('leave_requests.read')) OR app_manages(r.employee_id))
));

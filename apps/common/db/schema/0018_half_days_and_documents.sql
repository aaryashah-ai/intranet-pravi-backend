-- Leave for half a day, and supporting documents on a leave request.
ALTER TABLE leave_requests
    ADD COLUMN day_part text NOT NULL DEFAULT 'full' CHECK (day_part IN ('full', 'first_half', 'second_half')),
    ADD CONSTRAINT leave_requests_half_is_half_of_one_day
        CHECK (day_part = 'full' OR (leave_type = 'leave' AND from_day = to_day AND days = 0.5));

-- content_enc is encrypted by apps/hrms/queries/documents.py. The 5 MB limit applies before encryption.
CREATE TABLE leave_documents (
    id uuid PRIMARY KEY,
    request_id uuid NOT NULL REFERENCES leave_requests(id) ON DELETE RESTRICT,
    file_name text NOT NULL CHECK (length(btrim(file_name)) > 0),
    mime_type text NOT NULL CHECK (mime_type IN ('application/pdf', 'image/jpeg', 'image/png')),
    size_bytes integer NOT NULL CHECK (size_bytes BETWEEN 1 AND 5242880),
    content_sha256 text NOT NULL,
    content_enc bytea NOT NULL,
    uploaded_by uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    uploaded_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX leave_documents_request_idx ON leave_documents (request_id, uploaded_at);

-- Copied colleagues can read the request but not its documents.
ALTER TABLE leave_documents ENABLE ROW LEVEL SECURITY;
CREATE POLICY leave_documents_read ON leave_documents FOR SELECT USING (EXISTS (
    SELECT 1 FROM leave_requests AS r WHERE r.id = leave_documents.request_id AND (
        r.employee_id = (SELECT app_employee_id()) OR r.approver_id = (SELECT app_employee_id())
        OR (SELECT app_has_permission('leave.manage')) OR app_manages(r.employee_id))
));
CREATE POLICY leave_documents_add ON leave_documents FOR INSERT WITH CHECK (
    uploaded_by = (SELECT app_user_id()) AND EXISTS (
        SELECT 1 FROM leave_requests AS r WHERE r.id = leave_documents.request_id
            AND r.employee_id = (SELECT app_employee_id()) AND r.leave_type = 'leave' AND r.status IN ('pending', 'approved'))
);

-- Someone who is off for half a day can still decide requests that day.
CREATE OR REPLACE FUNCTION app_on_approved_leave(target_employee uuid, check_day date) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT COALESCE(SUM(CASE WHEN day_part = 'full' THEN 1 ELSE 0.5 END), 0) >= 1
    FROM leave_requests
    WHERE employee_id = target_employee AND status = 'approved' AND check_day BETWEEN from_day AND to_day
$$;

-- As in 0014, with day_part. The result columns change, so the function has to be created again.
DROP FUNCTION app_visible_leave(date, date);
CREATE FUNCTION app_visible_leave(range_from date, range_to date) RETURNS TABLE (
    id uuid, employee_id uuid, employee_name text, job_title text, team_id uuid, leave_type text,
    from_day date, to_day date, day_part text, days numeric, status text, access text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT r.id, r.employee_id, u.name, e.job_title, e.team_id,
        CASE WHEN a.leave_view = 'details' THEN r.leave_type END,
        CASE WHEN a.leave_view <> 'today' THEN r.from_day END,
        CASE WHEN a.leave_view <> 'today' THEN r.to_day END,
        CASE WHEN a.leave_view <> 'today' THEN r.day_part END,
        CASE WHEN a.leave_view <> 'today' THEN r.days END,
        r.status, a.access
    FROM app_leave_access() AS a
    JOIN leave_requests AS r ON r.employee_id = a.employee_id
    JOIN employees AS e ON e.id = r.employee_id
    JOIN users AS u ON u.id = e.user_id
    CROSS JOIN (SELECT (now() AT TIME ZONE 'Asia/Kolkata')::date AS today) AS clock
    WHERE r.leave_type = 'leave' AND r.status IN ('approved', 'pending') AND r.from_day <= range_to AND r.to_day >= range_from
        AND (a.access <> 'teammate' OR (
            r.to_day >= clock.today
            AND (r.status = 'approved' OR a.leave_view = 'details')
            -- Without the range check, asking for other dates would reveal how long the leave lasts.
            AND (a.leave_view <> 'today' OR (clock.today BETWEEN r.from_day AND r.to_day
                AND clock.today BETWEEN range_from AND range_to))))
$$;

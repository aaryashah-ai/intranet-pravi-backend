-- Additive leave constraints, immutability trigger, and query indexes.
-- Preserves 0001_initial.sql and 0002_departments_and_audit.sql.

-- Prevent duplicate leave_taken debits for the same leave request.
CREATE UNIQUE INDEX IF NOT EXISTS leave_entries_one_taken_per_request_uq
    ON leave_entries (request_id)
    WHERE kind = 'leave_taken' AND request_id IS NOT NULL;

-- Support escalation sweeps, escalated HR queues, and calendar/overlap lookups.
CREATE INDEX IF NOT EXISTS leave_requests_pending_escalate_idx
    ON leave_requests (requested_at)
    WHERE status = 'pending' AND escalated_at IS NULL;

CREATE INDEX IF NOT EXISTS leave_requests_escalated_pending_idx
    ON leave_requests (escalated_at)
    WHERE status = 'pending' AND escalated_at IS NOT NULL;

CREATE INDEX IF NOT EXISTS leave_requests_status_period_idx
    ON leave_requests (status, from_day, to_day);

-- Enforce append-only immutability on leave_entries at the database level.
CREATE OR REPLACE FUNCTION prevent_leave_entries_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'Leave entries are append-only';
END;
$$;

DROP TRIGGER IF EXISTS leave_entries_immutable ON leave_entries;
CREATE TRIGGER leave_entries_immutable
    BEFORE UPDATE OR DELETE OR TRUNCATE ON leave_entries
    FOR EACH STATEMENT EXECUTE FUNCTION prevent_leave_entries_mutation();

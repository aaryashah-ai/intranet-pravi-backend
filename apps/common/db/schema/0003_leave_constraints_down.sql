-- Reverse migration for 0003_leave_constraints.sql.
-- Drops only the additive trigger, function, and indexes created by 0003.

DROP TRIGGER IF EXISTS leave_entries_immutable ON leave_entries;
DROP FUNCTION IF EXISTS prevent_leave_entries_mutation();
DROP INDEX IF EXISTS leave_requests_status_period_idx;
DROP INDEX IF EXISTS leave_requests_escalated_pending_idx;
DROP INDEX IF EXISTS leave_requests_pending_escalate_idx;
DROP INDEX IF EXISTS leave_entries_one_taken_per_request_uq;

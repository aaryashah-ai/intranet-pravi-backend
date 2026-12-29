DROP INDEX interviews_sync_pending_idx;
ALTER TABLE interviews DROP COLUMN sync_lease_until, DROP COLUMN sync_error, DROP COLUMN next_sync_at, DROP COLUMN sync_attempts;

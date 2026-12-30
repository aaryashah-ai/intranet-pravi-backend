-- Stops while anything exists that the older version cannot hold.
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM settings WHERE leave_every <> 'quarter' OR leave_next_from IS NOT NULL OR leave_days <> trunc(leave_days))
        OR EXISTS (SELECT 1 FROM team_settings WHERE leave_days <> trunc(leave_days) OR leave_days > 30)
        OR EXISTS (SELECT 1 FROM leave_entries WHERE kind = 'quarter_credit' AND period !~ '^[0-9]{4}-Q[1-4]$') THEN
        RAISE EXCEPTION 'Leave is not given in whole days each quarter, or was not before';
    END IF;
END $$;
ALTER TABLE leave_entries DROP CONSTRAINT leave_entries_period_shape;
ALTER TABLE leave_entries ADD CONSTRAINT leave_entries_period_shape CHECK (
    (kind = 'quarter_credit' AND period IS NOT NULL AND period ~ '^[0-9]{4}-Q[1-4]$')
    OR (kind = 'year_end_expiry' AND period IS NOT NULL AND period ~ '^[0-9]{4}$')
    OR (kind IN ('leave_taken', 'correction') AND period IS NULL)
);
ALTER TABLE team_settings DROP CONSTRAINT team_settings_leave_days_check;
ALTER TABLE team_settings ALTER COLUMN leave_days TYPE integer;
ALTER TABLE team_settings RENAME COLUMN leave_days TO leave_days_per_quarter;
ALTER TABLE team_settings
    ADD CONSTRAINT team_settings_leave_days_per_quarter_check CHECK (leave_days_per_quarter BETWEEN 0 AND 30);
ALTER TABLE settings
    DROP COLUMN leave_next_days, DROP COLUMN leave_next_every, DROP COLUMN leave_next_from, DROP COLUMN leave_every,
    DROP CONSTRAINT settings_leave_days_halves;
ALTER TABLE settings ALTER COLUMN leave_days TYPE integer;
ALTER TABLE settings RENAME COLUMN leave_days TO leave_days_per_quarter;

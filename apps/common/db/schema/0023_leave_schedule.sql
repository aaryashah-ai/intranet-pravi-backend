-- How often leave days are given is a setting. It was always each quarter.
-- leave_days is the number given each time. Half days exist, so 2.5 a month is possible.
ALTER TABLE settings RENAME COLUMN leave_days_per_quarter TO leave_days;
ALTER TABLE settings ALTER COLUMN leave_days TYPE numeric(4, 1);
ALTER TABLE settings
    ADD CONSTRAINT settings_leave_days_halves CHECK (leave_days * 2 = trunc(leave_days * 2)),
    ADD COLUMN leave_every text NOT NULL DEFAULT 'quarter' CHECK (leave_every IN ('month', 'quarter', 'half_year', 'year')),
    -- A new schedule waits until the days already given are used up in time: a quarter's days cover its last month too.
    ADD COLUMN leave_next_days numeric(4, 1) CHECK (leave_next_days >= 0 AND leave_next_days * 2 = trunc(leave_next_days * 2)),
    ADD COLUMN leave_next_every text CHECK (leave_next_every IN ('month', 'quarter', 'half_year', 'year')),
    ADD COLUMN leave_next_from date,
    ADD CONSTRAINT settings_leave_next_complete
        CHECK (num_nonnulls(leave_next_days, leave_next_every, leave_next_from) IN (0, 3));

-- A team's own number is given as often as the company's.
ALTER TABLE team_settings RENAME COLUMN leave_days_per_quarter TO leave_days;
ALTER TABLE team_settings DROP CONSTRAINT team_settings_leave_days_per_quarter_check;
ALTER TABLE team_settings ALTER COLUMN leave_days TYPE numeric(4, 1);
ALTER TABLE team_settings
    ADD CONSTRAINT team_settings_leave_days_check CHECK (leave_days BETWEEN 0 AND 120 AND leave_days * 2 = trunc(leave_days * 2));

-- Credits keep the kind 'quarter_credit', because entries never change. The period says what they are for:
-- 2027-04, 2027-Q2, 2027-H1 or 2027.
ALTER TABLE leave_entries DROP CONSTRAINT leave_entries_period_shape;
ALTER TABLE leave_entries ADD CONSTRAINT leave_entries_period_shape CHECK (
    (kind = 'quarter_credit' AND period IS NOT NULL AND period ~ '^[0-9]{4}(-(0[1-9]|1[0-2]|Q[1-4]|H[12]))?$')
    OR (kind = 'year_end_expiry' AND period IS NOT NULL AND period ~ '^[0-9]{4}$')
    OR (kind IN ('leave_taken', 'correction') AND period IS NULL)
);

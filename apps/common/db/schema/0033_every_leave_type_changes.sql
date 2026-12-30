-- Birthday and wedding anniversary leave become rows of leave_types, so they are changed and removed like the others.
-- While on_date is set they are given as before: one day off on the date itself. Otherwise they have a balance.
ALTER TABLE leave_types
    ADD COLUMN special text UNIQUE CHECK (special IN ('birthday', 'anniversary')),
    -- Counts for the years from starts_on. In the years before that the other way applies.
    ADD COLUMN on_date boolean NOT NULL DEFAULT false,
    ALTER COLUMN created_by DROP NOT NULL,
    ADD CONSTRAINT leave_types_on_date_is_special CHECK (special IS NOT NULL OR NOT on_date),
    ADD CONSTRAINT leave_types_has_creator CHECK (special IS NOT NULL OR created_by IS NOT NULL);
INSERT INTO leave_types (name, leave_days, leave_every, starts_on, special, on_date) VALUES
    ('Birthday', 1, 'year', '2000-01-01', 'birthday', true),
    ('Wedding anniversary', 1, 'year', '2000-01-01', 'anniversary', true);

-- Ordinary leave stays in settings. When this is false nobody gets days for it or can ask for it.
ALTER TABLE settings ADD COLUMN leave_is_active boolean NOT NULL DEFAULT true;

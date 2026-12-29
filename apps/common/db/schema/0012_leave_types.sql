-- Birthday leave is one extra day a year. It never touches the leave ledger.
ALTER TABLE leave_requests ADD COLUMN leave_type text NOT NULL DEFAULT 'leave' CHECK (leave_type IN ('leave', 'birthday')),
    ADD CONSTRAINT leave_requests_birthday_is_one_day CHECK (leave_type <> 'birthday' OR (from_day = to_day AND days = 1));
CREATE UNIQUE INDEX leave_requests_one_birthday_per_year_uq ON leave_requests (employee_id, extract(year FROM from_day))
    WHERE leave_type = 'birthday' AND status IN ('pending', 'approved');

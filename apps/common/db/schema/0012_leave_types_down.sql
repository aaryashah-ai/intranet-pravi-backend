DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM leave_requests WHERE leave_type = 'birthday') THEN
        RAISE EXCEPTION 'Birthday leave exists and would become normal leave';
    END IF;
END $$;
DROP INDEX leave_requests_one_birthday_per_year_uq;
ALTER TABLE leave_requests DROP CONSTRAINT leave_requests_birthday_is_one_day, DROP COLUMN leave_type;

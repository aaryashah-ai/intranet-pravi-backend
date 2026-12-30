DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM leave_requests WHERE leave_type = 'anniversary')
        OR EXISTS (SELECT 1 FROM employees WHERE wedding_date_enc IS NOT NULL) THEN
        RAISE EXCEPTION 'Wedding dates or anniversary leave exist, and going back would lose them';
    END IF;
END $$;
DROP FUNCTION app_birthdays(date, date);
CREATE FUNCTION app_birthdays(range_from date, range_to date) RETURNS TABLE (employee_id uuid, employee_name text, day date)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT e.id, u.name, r.from_day
    FROM app_leave_access() AS a
    JOIN leave_requests AS r ON r.employee_id = a.employee_id
    JOIN employees AS e ON e.id = r.employee_id
    JOIN users AS u ON u.id = e.user_id
    WHERE a.access <> 'teammate' AND r.leave_type = 'birthday' AND r.status = 'approved'
        AND r.from_day BETWEEN range_from AND range_to AND u.is_active
        AND (e.left_on IS NULL OR e.left_on >= (now() AT TIME ZONE 'Asia/Kolkata')::date)
$$;
ALTER POLICY leave_requests_credit_birthday ON leave_requests
    WITH CHECK (leave_type = 'birthday' AND (SELECT app_has_permission('leave.manage'))
        AND employee_id IS DISTINCT FROM (SELECT app_employee_id()));
DROP INDEX leave_requests_one_birthday_per_year_uq;
CREATE UNIQUE INDEX leave_requests_one_birthday_per_year_uq ON leave_requests (employee_id, extract(year FROM from_day))
    WHERE leave_type = 'birthday' AND status IN ('pending', 'approved');
ALTER TABLE leave_requests
    DROP CONSTRAINT leave_requests_leave_type_check,
    DROP CONSTRAINT leave_requests_birthday_is_one_day,
    DROP CONSTRAINT leave_requests_birthday_is_credited,
    ADD CONSTRAINT leave_requests_leave_type_check CHECK (leave_type IN ('leave', 'birthday')),
    ADD CONSTRAINT leave_requests_birthday_is_one_day CHECK (leave_type <> 'birthday' OR (from_day = to_day AND days = 1)),
    ADD CONSTRAINT leave_requests_birthday_is_credited CHECK (leave_type <> 'birthday' OR status <> 'pending');
ALTER TABLE employees DROP COLUMN wedding_date, DROP COLUMN wedding_date_enc;

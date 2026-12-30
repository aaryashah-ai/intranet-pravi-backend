-- Wedding anniversary leave follows birthday leave: one day, on the date itself, credited and never requested.
-- The date shows that someone is married, so only the encrypted column is ever filled. The plain one keeps the same
-- shape as the other encrypted fields and goes away with them.
ALTER TABLE employees ADD COLUMN wedding_date date CHECK (wedding_date IS NULL), ADD COLUMN wedding_date_enc text;

-- The names below stay from when birthdays were the only credited leave.
ALTER TABLE leave_requests
    DROP CONSTRAINT leave_requests_leave_type_check,
    DROP CONSTRAINT leave_requests_birthday_is_one_day,
    DROP CONSTRAINT leave_requests_birthday_is_credited,
    ADD CONSTRAINT leave_requests_leave_type_check CHECK (leave_type IN ('leave', 'birthday', 'anniversary')),
    ADD CONSTRAINT leave_requests_birthday_is_one_day CHECK (leave_type = 'leave' OR (from_day = to_day AND days = 1)),
    ADD CONSTRAINT leave_requests_birthday_is_credited CHECK (leave_type = 'leave' OR status <> 'pending');
DROP INDEX leave_requests_one_birthday_per_year_uq;
CREATE UNIQUE INDEX leave_requests_one_birthday_per_year_uq
    ON leave_requests (employee_id, leave_type, extract(year FROM from_day))
    WHERE leave_type <> 'leave' AND status IN ('pending', 'approved');

ALTER POLICY leave_requests_credit_birthday ON leave_requests
    WITH CHECK (leave_type <> 'leave' AND (SELECT app_has_permission('leave.manage'))
        AND employee_id IS DISTINCT FROM (SELECT app_employee_id()));

-- As in 0017, with both kinds of day. PostgreSQL cannot add a column to the result of an existing function.
DROP FUNCTION app_birthdays(date, date);
CREATE FUNCTION app_birthdays(range_from date, range_to date)
RETURNS TABLE (employee_id uuid, employee_name text, day date, leave_type text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT e.id, u.name, r.from_day, r.leave_type
    FROM app_leave_access() AS a
    JOIN leave_requests AS r ON r.employee_id = a.employee_id
    JOIN employees AS e ON e.id = r.employee_id
    JOIN users AS u ON u.id = e.user_id
    WHERE a.access <> 'teammate' AND r.leave_type <> 'leave' AND r.status = 'approved'
        AND r.from_day BETWEEN range_from AND range_to AND u.is_active
        AND (e.left_on IS NULL OR e.left_on >= (now() AT TIME ZONE 'Asia/Kolkata')::date)
$$;

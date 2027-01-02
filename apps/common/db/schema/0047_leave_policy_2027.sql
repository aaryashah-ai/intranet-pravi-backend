-- Leave policy 1.1, in force from 1 January 2027.

-- 5.1.3: unused personal leave is carried over in full. No number means no limit.
ALTER TABLE settings ALTER COLUMN leave_carry_limit DROP NOT NULL;
UPDATE settings SET leave_carry_limit = NULL;
UPDATE team_settings SET leave_carry_limit = NULL;

-- 15.3: that includes what was unused on 31 December 2026, where the year-end job has already taken it off.
WITH returned AS (
    INSERT INTO leave_entries (employee_id, days, kind, note, created_by)
    SELECT employee_id, -days, 'correction', 'Carried over to 2027 under the leave policy', created_by
    FROM leave_entries WHERE kind = 'year_end_expiry' AND period = '2026' AND leave_type_id IS NULL
    RETURNING employee_id
)
SELECT app_recount_unpaid(employee_id) FROM returned;

-- Bereavement, paternity and maternity leave are asked for when the occasion comes. They have no balance, and
-- leave_days is the most days each time. 0 sets no number, for what the law decides.
ALTER TABLE leave_types
    ADD COLUMN per_occasion boolean NOT NULL DEFAULT false,
    ADD CONSTRAINT leave_types_occasion_is_added CHECK (NOT per_occasion OR special IS NULL),
    DROP CONSTRAINT leave_types_has_creator,
    ADD CONSTRAINT leave_types_has_creator CHECK (special IS NOT NULL OR per_occasion OR created_by IS NOT NULL);
INSERT INTO leave_types (name, leave_days, leave_every, starts_on, per_occasion)
SELECT added.name, added.days, 'year', DATE '2027-01-01', true
FROM (VALUES ('Bereavement', 3), ('Paternity', 6), ('Maternity', 0)) AS added(name, days)
WHERE NOT EXISTS (SELECT 1 FROM leave_types AS t WHERE t.is_active AND lower(t.name) = lower(added.name));

-- As in 0026. Leave without a balance is never unpaid.
CREATE OR REPLACE FUNCTION app_recount_unpaid(target_employee uuid) RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    WITH balance AS (
        SELECT leave_type_id, SUM(days) AS days FROM leave_entries WHERE employee_id = target_employee GROUP BY leave_type_id
    ), waiting AS (
        SELECT r.id, r.days, COALESCE(b.days, 0) - COALESCE(SUM(r.days) OVER (
            PARTITION BY r.leave_type_id ORDER BY r.requested_at, r.id ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING), 0) AS left_over
        FROM leave_requests AS r LEFT JOIN balance AS b ON b.leave_type_id IS NOT DISTINCT FROM r.leave_type_id
        WHERE r.employee_id = target_employee AND r.status = 'pending' AND r.leave_type = 'leave'
            AND NOT EXISTS (SELECT 1 FROM leave_types AS t WHERE t.id = r.leave_type_id AND t.per_occasion)
    )
    UPDATE leave_requests AS r SET unpaid_days = w.days - LEAST(w.days, GREATEST(w.left_over, 0))
    FROM waiting AS w
    WHERE w.id = r.id AND r.unpaid_days <> w.days - LEAST(w.days, GREATEST(w.left_over, 0))
$$;

-- 5.2: one day for a birthday or an anniversary. The person takes it on the date itself, without anyone's approval.
CREATE POLICY leave_requests_take_special ON leave_requests FOR INSERT WITH CHECK (
    leave_type <> 'leave' AND employee_id = (SELECT app_employee_id())
    AND status = 'approved' AND approver_id IS NULL AND decided_by = (SELECT app_user_id()));

-- As in 0036, and someone who took that day themselves can give it back before it comes.
CREATE OR REPLACE FUNCTION limit_own_leave_decisions() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.employee_id = app_employee_id() AND (
        (NEW.status IS DISTINCT FROM OLD.status AND NOT (NEW.status = 'cancelled' AND (
            OLD.status = 'pending'
            OR (OLD.status = 'approved' AND OLD.leave_type = 'leave' AND app_is_super_admin())
            OR (OLD.status = 'approved' AND OLD.leave_type <> 'leave' AND OLD.approver_id IS NULL
                AND OLD.from_day > (now() AT TIME ZONE 'Asia/Kolkata')::date))))
        OR (NEW.unpaid_days <> OLD.unpaid_days AND OLD.status <> 'pending')
        OR (NEW.from_day, NEW.to_day, NEW.day_part, NEW.starts_midday, NEW.ends_midday, NEW.days, NEW.leave_type_id)
            IS DISTINCT FROM (OLD.from_day, OLD.to_day, OLD.day_part, OLD.starts_midday, OLD.ends_midday, OLD.days, OLD.leave_type_id)
    ) THEN
        RAISE EXCEPTION 'Someone else must decide this leave' USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END $$;

-- Days that were booked ahead are given back, so that each person chooses their own. One inside other leave stays:
-- that leave was counted without it.
UPDATE leave_requests AS booked SET status = 'cancelled'
WHERE booked.leave_type <> 'leave' AND booked.status = 'approved'
    AND booked.from_day > (now() AT TIME ZONE 'Asia/Kolkata')::date
    AND NOT EXISTS (SELECT 1 FROM leave_requests AS other WHERE other.employee_id = booked.employee_id
        AND other.leave_type = 'leave' AND other.status IN ('pending', 'approved')
        AND booked.from_day BETWEEN other.from_day AND other.to_day);

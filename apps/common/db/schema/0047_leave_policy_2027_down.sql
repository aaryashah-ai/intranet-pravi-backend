-- Days that were carried over stay in the balances, and the days that were given back stay cancelled.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM leave_requests AS r JOIN leave_types AS t ON t.id = r.leave_type_id WHERE t.per_occasion) THEN
        RAISE EXCEPTION 'Bereavement, paternity or maternity leave has been asked for, and undoing this would lose it';
    END IF;
END $$;

DROP POLICY leave_requests_take_special ON leave_requests;

-- As in 0032, and applicants do not change which halves they asked for.
CREATE OR REPLACE FUNCTION limit_own_leave_decisions() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.employee_id = app_employee_id() AND (
        (NEW.status IS DISTINCT FROM OLD.status AND NOT (NEW.status = 'cancelled'
            AND (OLD.status = 'pending' OR (OLD.status = 'approved' AND OLD.leave_type = 'leave' AND app_is_super_admin()))))
        OR (NEW.unpaid_days <> OLD.unpaid_days AND OLD.status <> 'pending')
        OR (NEW.from_day, NEW.to_day, NEW.day_part, NEW.starts_midday, NEW.ends_midday, NEW.days, NEW.leave_type_id)
            IS DISTINCT FROM (OLD.from_day, OLD.to_day, OLD.day_part, OLD.starts_midday, OLD.ends_midday, OLD.days, OLD.leave_type_id)
    ) THEN
        RAISE EXCEPTION 'Someone else must decide this leave' USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION app_recount_unpaid(target_employee uuid) RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    WITH balance AS (
        SELECT leave_type_id, SUM(days) AS days FROM leave_entries WHERE employee_id = target_employee GROUP BY leave_type_id
    ), waiting AS (
        SELECT r.id, r.days, COALESCE(b.days, 0) - COALESCE(SUM(r.days) OVER (
            PARTITION BY r.leave_type_id ORDER BY r.requested_at, r.id ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING), 0) AS left_over
        FROM leave_requests AS r LEFT JOIN balance AS b ON b.leave_type_id IS NOT DISTINCT FROM r.leave_type_id
        WHERE r.employee_id = target_employee AND r.status = 'pending' AND r.leave_type = 'leave'
    )
    UPDATE leave_requests AS r SET unpaid_days = w.days - LEAST(w.days, GREATEST(w.left_over, 0))
    FROM waiting AS w
    WHERE w.id = r.id AND r.unpaid_days <> w.days - LEAST(w.days, GREATEST(w.left_over, 0))
$$;

DELETE FROM leave_types WHERE per_occasion;
ALTER TABLE leave_types
    DROP CONSTRAINT leave_types_has_creator,
    DROP CONSTRAINT leave_types_occasion_is_added,
    DROP COLUMN per_occasion,
    ADD CONSTRAINT leave_types_has_creator CHECK (special IS NOT NULL OR created_by IS NOT NULL);

UPDATE settings SET leave_carry_limit = 14 WHERE leave_carry_limit IS NULL;
ALTER TABLE settings ALTER COLUMN leave_carry_limit SET NOT NULL;

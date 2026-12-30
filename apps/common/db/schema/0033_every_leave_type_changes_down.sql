-- Stops while a choice was made that the older version cannot hold.
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM leave_types WHERE special IS NOT NULL AND NOT (on_date AND is_active AND starts_on <= now()))
        OR EXISTS (SELECT 1 FROM settings WHERE NOT leave_is_active)
        OR EXISTS (SELECT 1 FROM leave_types AS t WHERE t.special IS NOT NULL AND (
            EXISTS (SELECT 1 FROM leave_requests AS r WHERE r.leave_type_id = t.id)
            OR EXISTS (SELECT 1 FROM leave_entries AS e WHERE e.leave_type_id = t.id))) THEN
        RAISE EXCEPTION 'Leave, birthday or anniversary leave was changed or removed';
    END IF;
END $$;
ALTER TABLE settings DROP COLUMN leave_is_active;
DELETE FROM leave_types WHERE special IS NOT NULL;
ALTER TABLE leave_types
    DROP CONSTRAINT leave_types_has_creator,
    DROP CONSTRAINT leave_types_on_date_is_special,
    ALTER COLUMN created_by SET NOT NULL,
    DROP COLUMN on_date,
    DROP COLUMN special;

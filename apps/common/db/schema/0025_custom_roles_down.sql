DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM roles) THEN
        RAISE EXCEPTION 'Delete the created roles first, so that nobody keeps access without a role';
    END IF;
END $$;
ALTER TABLE users DROP CONSTRAINT users_custom_role_is_employee, DROP COLUMN custom_role_id;
DROP TABLE role_permissions;
DROP TABLE roles;

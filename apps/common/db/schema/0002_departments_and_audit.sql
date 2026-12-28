-- PRD A8, R3, R7 and audit immutability (A5). Preserve the deployed initial migration.
CREATE TABLE departments (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name text NOT NULL CHECK (length(btrim(name)) > 0),
    head_id uuid REFERENCES employees(id) ON DELETE RESTRICT,
    is_active boolean NOT NULL DEFAULT true
);
CREATE UNIQUE INDEX departments_name_ci_uq ON departments (lower(name));
CREATE INDEX departments_head_idx ON departments (head_id);

ALTER TABLE teams ADD COLUMN department_id uuid REFERENCES departments(id) ON DELETE RESTRICT;
ALTER TABLE teams ADD COLUMN is_active boolean NOT NULL DEFAULT true;
ALTER TABLE jobs ADD COLUMN department_id uuid REFERENCES departments(id) ON DELETE RESTRICT;

-- Legacy rows cannot be assigned to a real department without a human decision.
-- Keep them under one retired placeholder until their department is assigned.
DO $$
DECLARE legacy_department uuid;
BEGIN
    IF EXISTS (SELECT 1 FROM teams) OR EXISTS (SELECT 1 FROM jobs) THEN
        INSERT INTO departments (name, is_active)
        VALUES ('Unassigned (migration)', false) RETURNING id INTO legacy_department;
        UPDATE teams SET department_id = legacy_department;
        UPDATE jobs SET department_id = legacy_department;
    END IF;
END $$;
ALTER TABLE teams ALTER COLUMN department_id SET NOT NULL;
ALTER TABLE jobs ALTER COLUMN department_id SET NOT NULL;
CREATE INDEX teams_department_idx ON teams (department_id);
CREATE INDEX jobs_department_idx ON jobs (department_id);

UPDATE permissions SET description = 'Add people, edit their records, and deactivate accounts'
WHERE key = 'people.manage';
INSERT INTO permissions (key, name, description, default_roles)
VALUES ('departments.manage', 'Manage departments and teams',
        'Create, rename and retire departments and teams, and choose their leads',
        '["admin", "super_admin"]');

-- Existing grants stay unchanged. Provision the new power explicitly for existing accounts.
CREATE FUNCTION prevent_audit_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Audit events are append-only';
END $$;
CREATE TRIGGER audit_events_immutable
    BEFORE UPDATE OR DELETE OR TRUNCATE ON audit_events
    FOR EACH STATEMENT EXECUTE FUNCTION prevent_audit_mutation();

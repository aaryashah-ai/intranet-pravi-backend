-- Roles a super admin creates: a name with a set of permissions. users.role stays 'employee' for people with one, so
-- every check of the four built-in roles treats them as an employee. What they may do is in user_permissions, as always.
CREATE TABLE roles (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name text NOT NULL CHECK (length(btrim(name)) > 0),
    description text NOT NULL DEFAULT '',
    created_by uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX roles_name_ci_uq ON roles (lower(name));
CREATE INDEX roles_created_by_idx ON roles (created_by);
CREATE TABLE role_permissions (
    role_id uuid NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    permission_id uuid NOT NULL REFERENCES permissions(id) ON DELETE RESTRICT,
    PRIMARY KEY (role_id, permission_id)
);
CREATE INDEX role_permissions_permission_idx ON role_permissions (permission_id);

ALTER TABLE users
    ADD COLUMN custom_role_id uuid REFERENCES roles(id) ON DELETE RESTRICT,
    ADD CONSTRAINT users_custom_role_is_employee CHECK (custom_role_id IS NULL OR role = 'employee');
CREATE INDEX users_custom_role_idx ON users (custom_role_id);

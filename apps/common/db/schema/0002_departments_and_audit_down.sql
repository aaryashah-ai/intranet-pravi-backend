DROP TRIGGER audit_events_immutable ON audit_events;
DROP FUNCTION prevent_audit_mutation();
DELETE FROM user_permissions WHERE permission_id IN (
    SELECT id FROM permissions WHERE key = 'departments.manage'
);
DELETE FROM permissions WHERE key = 'departments.manage';
UPDATE permissions SET description = 'Add people, edit teams, and deactivate accounts'
WHERE key = 'people.manage';
ALTER TABLE jobs DROP COLUMN department_id;
ALTER TABLE teams DROP COLUMN department_id;
ALTER TABLE teams DROP COLUMN is_active;
DROP TABLE departments;

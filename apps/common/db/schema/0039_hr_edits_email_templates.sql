-- HR writes to candidates and new joiners every day, so they may change the wording too. A super admin can still take it away.
UPDATE permissions SET default_roles = default_roles || '["hr"]'
WHERE key = 'templates.edit' AND NOT default_roles ? 'hr';
INSERT INTO user_permissions (user_id, permission_id, granted_by)
SELECT u.id, p.id, u.id FROM users AS u CROSS JOIN permissions AS p
WHERE p.key = 'templates.edit' AND u.role = 'hr'
ON CONFLICT (user_id, permission_id) DO NOTHING;

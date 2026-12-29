-- New HR accounts also start with people and team administration, as the frontend shows when adding someone.
-- Existing grants stay unchanged. A super admin gives these powers to existing HR accounts.
UPDATE permissions SET default_roles = default_roles || '["hr"]'
WHERE key IN ('people.manage', 'departments.manage') AND NOT default_roles ? 'hr';

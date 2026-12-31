ALTER TABLE users DROP CONSTRAINT users_joining_check, DROP COLUMN is_joining, DROP COLUMN onboarding_id;
DROP TABLE stored_files, onboarding_files, onboarding_answers, onboardings, onboarding_questions;
DROP FUNCTION app_onboarding_id();
DELETE FROM user_permissions WHERE permission_id IN (SELECT id FROM permissions WHERE key = 'onboarding.manage');
DELETE FROM role_permissions WHERE permission_id IN (SELECT id FROM permissions WHERE key = 'onboarding.manage');
DELETE FROM permissions WHERE key = 'onboarding.manage';

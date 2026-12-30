-- People who were moved on stay in screening, and HR accounts keep the permission: a super admin can take it away.
UPDATE permissions SET default_roles = '["super_admin"]' WHERE key = 'interviews.schedule';
ALTER TABLE jobs DROP COLUMN opened_at;

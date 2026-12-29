DROP FUNCTION app_visible_leave(date, date);
DROP FUNCTION app_leave_access();
DROP TABLE team_settings;
ALTER TABLE settings DROP COLUMN member_leave_view, DROP COLUMN manager_leave_scope;

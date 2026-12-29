UPDATE permissions SET default_roles = default_roles - 'hr' WHERE key IN ('people.manage', 'departments.manage');

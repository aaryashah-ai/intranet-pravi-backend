-- Whoever has the access keeps it: it may have been given by hand.
UPDATE permissions SET default_roles = default_roles - 'hr' WHERE key = 'templates.edit';

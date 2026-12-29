-- Health data, so only the encrypted column is ever filled. The plain one keeps the same shape as the other
-- encrypted fields and goes away with them.
ALTER TABLE employees ADD COLUMN blood_group text CHECK (blood_group IS NULL), ADD COLUMN blood_group_enc text;

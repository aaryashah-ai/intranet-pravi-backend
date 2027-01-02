UPDATE permissions SET description = 'Change the two onboarding forms, open the answers and documents of new joiners and check them. Starting and verifying somebody also needs people.manage'
WHERE key = 'onboarding.manage';
ALTER TABLE onboarding_answers DROP COLUMN form_name, ALTER COLUMN section DROP DEFAULT;
ALTER TABLE onboardings ALTER COLUMN is_experienced DROP DEFAULT;
DROP INDEX onboarding_questions_fills_uq;
-- One question for each field of the employee record, as before: one that is in use goes first.
UPDATE onboarding_questions AS q SET fills = NULL FROM (
    SELECT id, row_number() OVER (PARTITION BY fills ORDER BY is_active DESC, position, id) AS place FROM onboarding_questions WHERE fills IS NOT NULL
) AS r WHERE r.id = q.id AND r.place > 1;
UPDATE onboarding_questions SET section = 'documents' WHERE kind = 'file';
UPDATE onboarding_questions AS q SET is_active = false FROM onboarding_forms AS f WHERE f.id = q.form_id AND NOT f.is_active;
ALTER TABLE onboarding_questions
    DROP COLUMN form_id,
    ALTER COLUMN section DROP DEFAULT,
    ADD CONSTRAINT onboarding_questions_fills_key UNIQUE (fills),
    ADD CONSTRAINT onboarding_questions_check CHECK (kind <> 'file' OR section = 'documents');
DROP TABLE onboarding_forms;

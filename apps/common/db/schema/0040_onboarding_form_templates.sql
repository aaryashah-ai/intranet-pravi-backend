-- Any number of onboarding forms instead of two fixed ones. HR keeps them as templates and chooses which ones a new joiner gets.
CREATE TABLE onboarding_forms (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name text NOT NULL CHECK (length(btrim(name)) > 0),
    -- Already chosen when HR starts somebody.
    is_default boolean NOT NULL DEFAULT false,
    is_active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_by uuid REFERENCES users(id) ON DELETE RESTRICT,
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX onboarding_forms_name_uq ON onboarding_forms (lower(name)) WHERE is_active;
CREATE INDEX onboarding_forms_updated_by_idx ON onboarding_forms (updated_by);

-- A form may ask for text and files together, and two forms may both ask for the phone number.
-- section, audience and is_experienced are not used any more. They stay until a later migration, for the version that is still online.
ALTER TABLE onboarding_questions
    ADD COLUMN form_id uuid REFERENCES onboarding_forms(id) ON DELETE RESTRICT,
    ALTER COLUMN section SET DEFAULT 'details',
    DROP CONSTRAINT onboarding_questions_fills_key,
    DROP CONSTRAINT onboarding_questions_check;
CREATE INDEX onboarding_questions_form_idx ON onboarding_questions (form_id);
CREATE UNIQUE INDEX onboarding_questions_fills_uq ON onboarding_questions (form_id, fills) WHERE is_active;
ALTER TABLE onboardings ALTER COLUMN is_experienced SET DEFAULT false;
ALTER TABLE onboarding_answers
    ALTER COLUMN section SET DEFAULT 'details',
    ADD COLUMN form_name text NOT NULL DEFAULT 'Onboarding form';

-- The two forms become templates. What only experienced people were asked for becomes a third one, which HR adds when it is needed.
INSERT INTO onboarding_forms (name, is_default) VALUES ('Personal details', true);
INSERT INTO onboarding_forms (name, is_default) VALUES ('Documents', true);
INSERT INTO onboarding_forms (name, is_default) VALUES ('Previous employment', false);
UPDATE onboarding_questions AS q SET form_id = f.id FROM onboarding_forms AS f
WHERE f.name = CASE WHEN q.audience = 'experienced' THEN 'Previous employment' WHEN q.section = 'details' THEN 'Personal details' ELSE 'Documents' END;
UPDATE onboarding_answers AS x SET form_name = f.name
FROM onboarding_questions AS q JOIN onboarding_forms AS f ON f.id = q.form_id WHERE q.id = x.question_id;
UPDATE onboarding_forms AS f SET is_active = false
WHERE NOT EXISTS (SELECT 1 FROM onboarding_questions AS q WHERE q.form_id = f.id AND q.is_active);

UPDATE permissions SET description = 'Change the onboarding forms, open the answers and documents of new joiners and check them. Starting and verifying somebody also needs people.manage'
WHERE key = 'onboarding.manage';

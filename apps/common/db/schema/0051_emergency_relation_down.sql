-- Questions that somebody has answered or is answering stay, as plain questions of their form.
UPDATE onboarding_questions SET fills = NULL WHERE fills = 'emergency_contact_relation';
DELETE FROM onboarding_questions AS q WHERE q.label = 'Relation with emergency contact' AND q.fills IS NULL
    AND NOT EXISTS (SELECT 1 FROM onboarding_answers AS x WHERE x.question_id = q.id);

ALTER TABLE onboarding_questions
    DROP CONSTRAINT onboarding_questions_fills_check,
    ADD CONSTRAINT onboarding_questions_fills_check CHECK (fills IN ('name', 'phone', 'date_of_birth', 'address',
        'emergency_contact_name', 'emergency_contact_phone', 'blood_group', 'wedding_date'));

ALTER TABLE employees DROP COLUMN emergency_contact_relation, DROP COLUMN emergency_contact_relation_enc;

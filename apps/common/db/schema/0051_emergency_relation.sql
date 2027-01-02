-- How the emergency contact is related to the person. Only the encrypted column is ever filled, as with the other private details.
ALTER TABLE employees ADD COLUMN emergency_contact_relation text CHECK (emergency_contact_relation IS NULL),
    ADD COLUMN emergency_contact_relation_enc text;

ALTER TABLE onboarding_questions
    DROP CONSTRAINT onboarding_questions_fills_check,
    ADD CONSTRAINT onboarding_questions_fills_check CHECK (fills IN ('name', 'phone', 'date_of_birth', 'address',
        'emergency_contact_name', 'emergency_contact_relation', 'emergency_contact_phone', 'blood_group', 'wedding_date'));

-- Every form that asks for an emergency contact asks for the relation right after it.
INSERT INTO onboarding_questions (form_id, position, fills, kind, label, help, is_required, may_come_later, max_files, choices)
SELECT q.form_id, q.position + 5, 'emergency_contact_relation', 'choice', 'Relation with emergency contact', '', true, false, 1,
    '["Father","Mother","Wife","Husband","Brother","Sister","Son","Daughter","Friend","Other"]'
FROM onboarding_questions AS q JOIN onboarding_forms AS f ON f.id = q.form_id
WHERE q.fills = 'emergency_contact_name' AND q.is_active AND f.is_active;

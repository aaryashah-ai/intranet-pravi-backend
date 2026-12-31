-- From the accepted offer to an employee with access: the company account, the two forms of a new joiner, their answers and files.
INSERT INTO permissions (key, name, description, default_roles) VALUES
    ('onboarding.manage', 'Onboard new joiners', 'Change the two onboarding forms, open the answers and documents of new joiners and check them. Starting and verifying somebody also needs people.manage',
     '["super_admin", "hr"]');
INSERT INTO user_permissions (user_id, permission_id, granted_by)
SELECT u.id, p.id, u.id FROM users AS u CROSS JOIN permissions AS p
WHERE p.key = 'onboarding.manage' AND u.role IN ('super_admin', 'hr')
ON CONFLICT (user_id, permission_id) DO NOTHING;

-- The two forms, personal details and documents. HR changes them; what was already sent keeps the questions it had.
CREATE TABLE onboarding_questions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    fills text UNIQUE CHECK (fills IN ('name', 'phone', 'date_of_birth', 'address', 'emergency_contact_name',
        'emergency_contact_phone', 'blood_group', 'wedding_date')),
    section text NOT NULL CHECK (section IN ('details', 'documents')),
    label text NOT NULL CHECK (length(btrim(label)) > 0),
    help text NOT NULL DEFAULT '',
    kind text NOT NULL CHECK (kind IN ('text', 'long_text', 'phone', 'date', 'choice', 'file')),
    choices jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(choices) = 'array'),
    is_required boolean NOT NULL DEFAULT false,
    audience text NOT NULL DEFAULT 'everyone' CHECK (audience IN ('everyone', 'experienced', 'freshers')),
    may_come_later boolean NOT NULL DEFAULT false,
    max_files smallint NOT NULL DEFAULT 1 CHECK (max_files BETWEEN 1 AND 5),
    position integer NOT NULL,
    is_active boolean NOT NULL DEFAULT true,
    updated_by uuid REFERENCES users(id) ON DELETE RESTRICT,
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK (kind <> 'file' OR section = 'documents'),
    CHECK (kind <> 'choice' OR jsonb_array_length(choices) > 1)
);
CREATE INDEX onboarding_questions_updated_by_idx ON onboarding_questions (updated_by);

CREATE TABLE onboardings (
    id uuid PRIMARY KEY,
    application_id uuid REFERENCES applications(id) ON DELETE RESTRICT,
    is_practice boolean NOT NULL,
    status text NOT NULL DEFAULT 'creating' CHECK (status IN ('creating', 'needs_help', 'sent', 'to_verify', 'sent_back', 'done', 'stopped')),
    full_name text NOT NULL,
    contact_email_enc text,
    contact_email_hmac text,
    job_title text NOT NULL,
    joining_on date,
    team_id uuid REFERENCES teams(id) ON DELETE RESTRICT,
    manager_id uuid REFERENCES employees(id) ON DELETE RESTRICT,
    is_experienced boolean NOT NULL,
    due_on date NOT NULL,
    hr_id uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    -- A new number makes every older link useless. The key itself is never stored.
    link_version integer NOT NULL DEFAULT 1,
    link_until timestamptz,
    notice_version text,
    notice_at timestamptz,
    submitted_at timestamptz,
    reminders smallint NOT NULL DEFAULT 0,
    reminded_on date,
    company_email text NOT NULL,
    role text NOT NULL DEFAULT 'employee' CHECK (role IN ('employee', 'hr', 'admin', 'super_admin')),
    google_by_hand boolean NOT NULL DEFAULT false,
    google_id text,
    google_made_at timestamptz,
    google_closed_at timestamptz,
    attempts smallint NOT NULL DEFAULT 0,
    next_attempt_at timestamptz NOT NULL DEFAULT now(),
    lease_until timestamptz,
    problem text,
    first_password_enc text,
    first_password_until timestamptz,
    verified_by uuid REFERENCES users(id) ON DELETE RESTRICT,
    verified_at timestamptz,
    done_at timestamptz,
    employee_id uuid UNIQUE REFERENCES employees(id) ON DELETE RESTRICT,
    stopped_at timestamptz,
    cleared_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((status = 'stopped') = (stopped_at IS NOT NULL)),
    CHECK (NOT is_practice OR google_id IS NULL)
);
CREATE UNIQUE INDEX onboardings_application_uq ON onboardings (application_id) WHERE status <> 'stopped';
CREATE UNIQUE INDEX onboardings_open_person_uq ON onboardings (contact_email_hmac) WHERE status NOT IN ('done', 'stopped');
CREATE INDEX onboardings_status_idx ON onboardings (status, created_at);
CREATE INDEX onboardings_team_idx ON onboardings (team_id);
CREATE INDEX onboardings_manager_idx ON onboardings (manager_id);
CREATE INDEX onboardings_hr_idx ON onboardings (hr_id);
CREATE INDEX onboardings_verified_by_idx ON onboardings (verified_by);

-- The login of a new joiner. While is_joining is true it opens the two forms and nothing else.
ALTER TABLE users ADD COLUMN onboarding_id uuid UNIQUE REFERENCES onboardings(id) ON DELETE RESTRICT,
    ADD COLUMN is_joining boolean NOT NULL DEFAULT false,
    ADD CONSTRAINT users_joining_check CHECK (NOT is_joining OR onboarding_id IS NOT NULL);

CREATE TABLE onboarding_answers (
    id uuid PRIMARY KEY,
    onboarding_id uuid NOT NULL REFERENCES onboardings(id) ON DELETE CASCADE,
    question_id uuid NOT NULL REFERENCES onboarding_questions(id) ON DELETE RESTRICT,
    -- The question as it was when the form was sent.
    fills text,
    section text NOT NULL,
    label text NOT NULL,
    help text NOT NULL,
    kind text NOT NULL,
    choices jsonb NOT NULL,
    is_required boolean NOT NULL,
    may_come_later boolean NOT NULL,
    max_files smallint NOT NULL,
    position integer NOT NULL,
    value_enc text,
    later_on date,
    state text NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'ok', 'again')),
    reason text,
    checked_by uuid REFERENCES users(id) ON DELETE RESTRICT,
    checked_at timestamptz,
    changed_at timestamptz,
    UNIQUE (onboarding_id, question_id),
    CHECK ((state = 'again') = (reason IS NOT NULL))
);
CREATE INDEX onboarding_answers_question_idx ON onboarding_answers (question_id);
CREATE INDEX onboarding_answers_checked_by_idx ON onboarding_answers (checked_by);

-- What is known about a file. The encrypted file itself is in S3, or in stored_files in practice mode.
CREATE TABLE onboarding_files (
    id uuid PRIMARY KEY,
    onboarding_id uuid NOT NULL REFERENCES onboardings(id) ON DELETE CASCADE,
    answer_id uuid NOT NULL REFERENCES onboarding_answers(id) ON DELETE CASCADE,
    storage_key text NOT NULL UNIQUE,
    file_name text NOT NULL,
    mime_type text NOT NULL,
    size_bytes integer NOT NULL CHECK (size_bytes > 0),
    content_sha256 char(64) NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    uploaded_at timestamptz NOT NULL DEFAULT now(),
    removed_at timestamptz
);
CREATE INDEX onboarding_files_answer_idx ON onboarding_files (answer_id);
CREATE INDEX onboarding_files_onboarding_idx ON onboarding_files (onboarding_id);

-- Takes the place of S3 in practice mode. Always empty in production.
CREATE TABLE stored_files (
    storage_key text PRIMARY KEY,
    content bytea NOT NULL,
    saved_at timestamptz NOT NULL DEFAULT now()
);

-- After the login of the new joiner is checked, or the private link, the application names the one onboarding they may use.
CREATE FUNCTION app_onboarding_id() RETURNS uuid LANGUAGE sql STABLE AS $$
    SELECT nullif(current_setting('app.onboarding_id', true), '')::uuid
$$;

ALTER TABLE onboardings ENABLE ROW LEVEL SECURITY;
-- People who work with candidates see the status in the ATS and stop it when somebody does not join. The private columns are encrypted.
CREATE POLICY onboardings_read ON onboardings FOR SELECT USING (
    id = (SELECT app_onboarding_id()) OR (SELECT app_has_permission('onboarding.manage')) OR (SELECT app_has_permission('candidates.manage')));
CREATE POLICY onboardings_start ON onboardings FOR INSERT WITH CHECK ((SELECT app_has_permission('onboarding.manage')));
CREATE POLICY onboardings_change ON onboardings FOR UPDATE USING (
    id = (SELECT app_onboarding_id()) OR (SELECT app_has_permission('onboarding.manage')) OR (SELECT app_has_permission('candidates.manage')));

ALTER TABLE onboarding_answers ENABLE ROW LEVEL SECURITY;
CREATE POLICY onboarding_answers_all ON onboarding_answers USING (
    onboarding_id = (SELECT app_onboarding_id()) OR (SELECT app_has_permission('onboarding.manage')));

ALTER TABLE onboarding_files ENABLE ROW LEVEL SECURITY;
CREATE POLICY onboarding_files_all ON onboarding_files USING (
    onboarding_id = (SELECT app_onboarding_id()) OR (SELECT app_has_permission('onboarding.manage')));

ALTER TABLE stored_files ENABLE ROW LEVEL SECURITY;
CREATE POLICY stored_files_read ON stored_files FOR SELECT USING (
    EXISTS (SELECT 1 FROM onboarding_files AS f WHERE f.storage_key = stored_files.storage_key));
CREATE POLICY stored_files_save ON stored_files FOR INSERT WITH CHECK (
    (SELECT app_onboarding_id()) IS NOT NULL OR (SELECT app_has_permission('onboarding.manage')));

INSERT INTO onboarding_questions (position, section, fills, kind, label, help, is_required, audience, may_come_later, max_files, choices) VALUES
    (10, 'details', 'name', 'text', 'Full name', 'As on your PAN card', true, 'everyone', false, 1, '[]'),
    (20, 'details', 'date_of_birth', 'date', 'Date of birth', '', true, 'everyone', false, 1, '[]'),
    (30, 'details', 'phone', 'phone', 'Phone', '', true, 'everyone', false, 1, '[]'),
    (40, 'details', 'address', 'long_text', 'Home address', '', true, 'everyone', false, 1, '[]'),
    (50, 'details', 'emergency_contact_name', 'text', 'Emergency contact', '', true, 'everyone', false, 1, '[]'),
    (60, 'details', 'emergency_contact_phone', 'phone', 'Emergency contact number', '', true, 'everyone', false, 1, '[]'),
    (70, 'details', 'blood_group', 'choice', 'Blood group', '', false, 'everyone', false, 1, '["A+","A-","B+","B-","AB+","AB-","O+","O-"]'),
    (80, 'details', 'wedding_date', 'date', 'Wedding anniversary', '', false, 'everyone', false, 1, '[]'),
    (110, 'documents', NULL, 'file', 'PAN card', '', true, 'everyone', false, 1, '[]'),
    (120, 'documents', NULL, 'file', 'Photo ID and address proof', 'Passport, driving licence or voter ID', true, 'everyone', false, 2, '[]'),
    (130, 'documents', NULL, 'file', 'Passport-size photo', '', true, 'everyone', false, 1, '[]'),
    (140, 'documents', NULL, 'file', 'Highest degree certificate or mark sheet', '', true, 'everyone', false, 2, '[]'),
    (150, 'documents', NULL, 'file', 'Class 10 and 12 mark sheets', '', false, 'everyone', false, 2, '[]'),
    (160, 'documents', NULL, 'file', 'Cancelled cheque or bank passbook page', '', true, 'everyone', false, 1, '[]'),
    (170, 'documents', NULL, 'file', 'Signed offer letter', '', true, 'everyone', false, 1, '[]'),
    (180, 'documents', NULL, 'file', 'Last three salary slips', '', true, 'experienced', false, 3, '[]'),
    (190, 'documents', NULL, 'file', 'Relieving letter', '', true, 'experienced', true, 1, '[]'),
    (200, 'documents', NULL, 'file', 'PF declaration', 'With your UAN', true, 'experienced', false, 1, '[]'),
    (210, 'documents', NULL, 'file', 'Income and tax statement of your last employer', '', false, 'experienced', true, 1, '[]');

-- Pravi Intranet schema v2. Source: pravi-schema.md (28 December 2026).
-- Business tables are managed by this SQL migration. Application data reads and writes use parameterized SQL.

CREATE TABLE users (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email text NOT NULL,
    name text NOT NULL,
    role text NOT NULL CHECK (role IN ('employee', 'hr', 'admin', 'super_admin')),
    is_active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT users_email_not_blank CHECK (length(btrim(email)) > 0),
    CONSTRAINT users_name_not_blank CHECK (length(btrim(name)) > 0)
);
CREATE UNIQUE INDEX users_email_ci_uq ON users (lower(email));

CREATE TABLE permissions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    key text NOT NULL UNIQUE,
    name text NOT NULL,
    description text NOT NULL DEFAULT '',
    default_roles jsonb NOT NULL DEFAULT '[]'::jsonb,
    CONSTRAINT permissions_default_roles_array CHECK (jsonb_typeof(default_roles) = 'array')
);

CREATE TABLE user_permissions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    permission_id uuid NOT NULL REFERENCES permissions(id) ON DELETE RESTRICT,
    granted_by uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    granted_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT user_permissions_one_tick UNIQUE (user_id, permission_id)
);
CREATE INDEX user_permissions_permission_idx ON user_permissions (permission_id);
CREATE INDEX user_permissions_granted_by_idx ON user_permissions (granted_by);

CREATE TABLE teams (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name text NOT NULL UNIQUE,
    manager_id uuid,
    parent_team_id uuid REFERENCES teams(id) ON DELETE RESTRICT
);
CREATE INDEX teams_parent_team_idx ON teams (parent_team_id);
CREATE INDEX teams_manager_idx ON teams (manager_id);

CREATE TABLE employees (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL UNIQUE REFERENCES users(id) ON DELETE RESTRICT,
    job_title text NOT NULL,
    team_id uuid REFERENCES teams(id) ON DELETE RESTRICT,
    manager_id uuid REFERENCES employees(id) ON DELETE RESTRICT,
    meeting_provider text NOT NULL DEFAULT 'google_meet'
        CHECK (meeting_provider IN ('google_meet', 'zoom', 'in_person')),
    joined_on date NOT NULL,
    left_on date,
    application_id uuid UNIQUE,
    phone text,
    personal_email text,
    date_of_birth date,
    address text,
    emergency_contact_name text,
    emergency_contact_phone text,
    CONSTRAINT employees_not_own_manager CHECK (manager_id IS NULL OR manager_id <> id),
    CONSTRAINT employees_valid_dates CHECK (left_on IS NULL OR left_on >= joined_on)
);
CREATE INDEX employees_team_idx ON employees (team_id);
CREATE INDEX employees_manager_idx ON employees (manager_id);
ALTER TABLE teams ADD CONSTRAINT teams_manager_fk
    FOREIGN KEY (manager_id) REFERENCES employees(id) ON DELETE RESTRICT;

CREATE TABLE employee_documents (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    employee_id uuid NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    doc_type text NOT NULL,
    storage_key text NOT NULL UNIQUE,
    file_name text NOT NULL,
    mime_type text NOT NULL,
    size_bytes bigint NOT NULL CHECK (size_bytes > 0),
    uploaded_by uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    uploaded_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX employee_documents_employee_idx ON employee_documents (employee_id);
CREATE INDEX employee_documents_uploaded_by_idx ON employee_documents (uploaded_by);

CREATE TABLE jobs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    slug text NOT NULL UNIQUE,
    title text NOT NULL,
    location text NOT NULL,
    description text NOT NULL,
    hiring_manager_id uuid REFERENCES employees(id) ON DELETE RESTRICT,
    status text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'open', 'on_hold', 'closed')),
    created_by uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    created_at timestamptz NOT NULL DEFAULT now(),
    closed_at timestamptz,
    CONSTRAINT jobs_closed_at_matches_status CHECK ((status = 'closed') = (closed_at IS NOT NULL))
);
CREATE INDEX jobs_status_idx ON jobs (status);
CREATE INDEX jobs_hiring_manager_idx ON jobs (hiring_manager_id);
CREATE INDEX jobs_created_by_idx ON jobs (created_by);

CREATE TABLE job_channels (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    job_id uuid NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    platform text NOT NULL CHECK (platform IN ('career_page', 'linkedin', 'indeed')),
    status text NOT NULL DEFAULT 'to_post' CHECK (status IN ('to_post', 'live', 'closed')),
    tracking_code text NOT NULL UNIQUE,
    posting_url text,
    posted_by uuid REFERENCES users(id) ON DELETE RESTRICT,
    posted_at timestamptz,
    CONSTRAINT job_channels_one_platform UNIQUE (job_id, platform),
    CONSTRAINT job_channels_posted_fields CHECK (
        (status <> 'live') OR (posted_by IS NOT NULL AND posted_at IS NOT NULL)
    )
);
CREATE INDEX job_channels_posted_by_idx ON job_channels (posted_by);

CREATE TABLE candidates (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    full_name text NOT NULL,
    email text NOT NULL,
    phone text,
    city text,
    experience_years numeric(5, 2) CHECK (experience_years IS NULL OR experience_years >= 0),
    notice_period_days integer CHECK (notice_period_days IS NULL OR notice_period_days >= 0),
    class_10 text,
    class_12 text,
    degree text,
    masters text,
    skills jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(skills) = 'array'),
    consent_at timestamptz,
    consent_version text,
    delete_after date NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT candidates_name_not_blank CHECK (length(btrim(full_name)) > 0),
    CONSTRAINT candidates_email_not_blank CHECK (length(btrim(email)) > 0),
    CONSTRAINT candidates_consent_fields CHECK ((consent_at IS NULL) = (consent_version IS NULL))
);
CREATE UNIQUE INDEX candidates_email_ci_uq ON candidates (lower(email));
CREATE INDEX candidates_full_name_search_idx ON candidates (lower(full_name));
CREATE INDEX candidates_email_search_idx ON candidates (lower(email));
CREATE INDEX candidates_delete_after_idx ON candidates (delete_after);

CREATE TABLE applications (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    candidate_id uuid NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
    job_id uuid NOT NULL REFERENCES jobs(id) ON DELETE RESTRICT,
    channel text NOT NULL CHECK (channel IN ('career_page', 'linkedin', 'indeed', 'referral', 'email', 'import')),
    stage text NOT NULL DEFAULT 'applied' CHECK (stage IN (
        'applied', 'in_review', 'shortlisted', 'screened', 'interviewing', 'offer',
        'hired', 'on_hold', 'rejected', 'withdrawn'
    )),
    referred_by uuid REFERENCES employees(id) ON DELETE RESTRICT,
    applied_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT applications_one_candidate_job UNIQUE (candidate_id, job_id)
);
CREATE INDEX applications_job_stage_idx ON applications (job_id, stage);
CREATE INDEX applications_stage_applied_idx ON applications (stage, applied_at DESC);
CREATE INDEX applications_channel_idx ON applications (channel);
CREATE INDEX applications_referred_by_idx ON applications (referred_by);
ALTER TABLE employees ADD CONSTRAINT employees_application_fk
    FOREIGN KEY (application_id) REFERENCES applications(id) ON DELETE SET NULL;

CREATE TABLE resumes (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    application_id uuid NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    storage_key text NOT NULL UNIQUE,
    file_name text NOT NULL,
    mime_type text NOT NULL CHECK (mime_type IN (
        'application/pdf',
        'application/msword',
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
    )),
    size_bytes bigint NOT NULL CHECK (size_bytes > 0 AND size_bytes <= 5242880),
    uploaded_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX resumes_application_idx ON resumes (application_id);

CREATE TABLE stage_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    application_id uuid NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    from_stage text,
    to_stage text NOT NULL,
    changed_by uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    reason text,
    changed_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX stage_events_application_time_idx ON stage_events (application_id, changed_at DESC);
CREATE INDEX stage_events_changed_by_idx ON stage_events (changed_by);

CREATE TABLE application_job_moves (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    application_id uuid NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    from_job_id uuid NOT NULL REFERENCES jobs(id) ON DELETE RESTRICT,
    to_job_id uuid NOT NULL REFERENCES jobs(id) ON DELETE RESTRICT,
    moved_by uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    moved_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT application_job_moves_different_jobs CHECK (from_job_id <> to_job_id)
);
CREATE INDEX application_job_moves_application_time_idx ON application_job_moves (application_id, moved_at);
CREATE INDEX application_job_moves_from_job_idx ON application_job_moves (from_job_id);
CREATE INDEX application_job_moves_to_job_idx ON application_job_moves (to_job_id);
CREATE INDEX application_job_moves_moved_by_idx ON application_job_moves (moved_by);

CREATE TABLE reviews (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    application_id uuid NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    reviewer_id uuid NOT NULL REFERENCES employees(id) ON DELETE RESTRICT,
    assigned_by uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    assigned_at timestamptz NOT NULL DEFAULT now(),
    due_at timestamptz NOT NULL CHECK (due_at > assigned_at),
    reminded_at timestamptz,
    batch_id uuid NOT NULL,
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'done', 'withdrawn')),
    decision text CHECK (decision IS NULL OR decision IN ('shortlist', 'not_shortlist', 'other_role')),
    suggested_job_id uuid REFERENCES jobs(id) ON DELETE RESTRICT,
    reason text,
    decided_at timestamptz,
    CONSTRAINT reviews_done_has_decision CHECK (status <> 'done' OR decision IS NOT NULL),
    CONSTRAINT reviews_done_has_time CHECK (status <> 'done' OR decided_at IS NOT NULL),
    CONSTRAINT reviews_other_role_has_job CHECK (
        (decision = 'other_role' AND suggested_job_id IS NOT NULL)
        OR (decision IS DISTINCT FROM 'other_role' AND suggested_job_id IS NULL)
    ),
    CONSTRAINT reviews_pending_has_no_decision CHECK (status = 'done' OR (decision IS NULL AND decided_at IS NULL))
);
CREATE UNIQUE INDEX reviews_one_pending_per_application_uq ON reviews (application_id) WHERE status = 'pending';
CREATE INDEX reviews_reviewer_status_idx ON reviews (reviewer_id, status);
CREATE INDEX reviews_application_idx ON reviews (application_id);
CREATE INDEX reviews_due_pending_idx ON reviews (due_at) WHERE status = 'pending';
CREATE INDEX reviews_batch_idx ON reviews (batch_id);
CREATE INDEX reviews_assigned_by_idx ON reviews (assigned_by);
CREATE INDEX reviews_suggested_job_idx ON reviews (suggested_job_id);

CREATE TABLE screening_calls (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    application_id uuid NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    called_by uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    called_at timestamptz NOT NULL DEFAULT now(),
    outcome text NOT NULL CHECK (outcome IN ('connected', 'no_answer', 'call_back', 'not_interested')),
    callback_at timestamptz,
    experience_years numeric(5, 2) CHECK (experience_years IS NULL OR experience_years >= 0),
    current_pay integer CHECK (current_pay IS NULL OR current_pay >= 0),
    expected_pay integer CHECK (expected_pay IS NULL OR expected_pay >= 0),
    notice_period_days integer CHECK (notice_period_days IS NULL OR notice_period_days >= 0),
    can_join_from date,
    city text,
    willing_to_relocate boolean,
    work_mode text,
    other_offers text,
    reason_for_moving text,
    recommendation text CHECK (recommendation IS NULL OR recommendation IN ('proceed', 'hold', 'reject')),
    notes text,
    CONSTRAINT screening_callback_required CHECK ((outcome = 'call_back') = (callback_at IS NOT NULL)),
    CONSTRAINT screening_connected_has_recommendation CHECK (outcome <> 'connected' OR recommendation IS NOT NULL)
);
CREATE INDEX screening_calls_callback_idx ON screening_calls (callback_at) WHERE outcome = 'call_back';
CREATE INDEX screening_calls_application_idx ON screening_calls (application_id);
CREATE INDEX screening_calls_called_by_idx ON screening_calls (called_by);

CREATE TABLE interviews (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    application_id uuid NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    round integer NOT NULL CHECK (round BETWEEN 1 AND 6),
    round_name text NOT NULL,
    status text NOT NULL DEFAULT 'scheduled' CHECK (status IN ('scheduled', 'cancelled')),
    starts_at timestamptz NOT NULL,
    ends_at timestamptz NOT NULL,
    provider text NOT NULL CHECK (provider IN ('google_meet', 'zoom', 'in_person')),
    reschedule_reason text,
    scheduled_by uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    meeting_link text,
    calendar_event_id text,
    zoom_meeting_id text,
    CONSTRAINT interviews_valid_time CHECK (ends_at > starts_at),
    CONSTRAINT interviews_reschedule_reason_nonblank CHECK (reschedule_reason IS NULL OR length(btrim(reschedule_reason)) > 0)
);
CREATE UNIQUE INDEX interviews_one_scheduled_round_uq
    ON interviews (application_id, round) WHERE status = 'scheduled';
CREATE INDEX interviews_application_idx ON interviews (application_id);
CREATE INDEX interviews_scheduled_start_idx ON interviews (starts_at) WHERE status = 'scheduled';
CREATE INDEX interviews_scheduled_by_idx ON interviews (scheduled_by);

CREATE TABLE interview_panel (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    interview_id uuid NOT NULL REFERENCES interviews(id) ON DELETE CASCADE,
    interviewer_id uuid NOT NULL REFERENCES employees(id) ON DELETE RESTRICT,
    CONSTRAINT interview_panel_one_seat_per_interviewer UNIQUE (interview_id, interviewer_id)
);
CREATE INDEX interview_panel_interviewer_idx ON interview_panel (interviewer_id);

CREATE TABLE feedback (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    interview_id uuid NOT NULL UNIQUE REFERENCES interviews(id) ON DELETE CASCADE,
    submitted_by uuid NOT NULL REFERENCES employees(id) ON DELETE RESTRICT,
    answers jsonb NOT NULL,
    follow_ups jsonb NOT NULL DEFAULT '[]'::jsonb,
    note text,
    result text NOT NULL CHECK (result IN ('cleared', 'rejected')),
    confidential boolean NOT NULL DEFAULT false,
    submitted_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT feedback_answers_array CHECK (jsonb_typeof(answers) = 'array'),
    CONSTRAINT feedback_follow_ups_array CHECK (jsonb_typeof(follow_ups) = 'array')
);
CREATE INDEX feedback_submitted_by_idx ON feedback (submitted_by);

CREATE TABLE feedback_skips (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    interview_id uuid NOT NULL REFERENCES interviews(id) ON DELETE CASCADE,
    asked_by uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    reason text NOT NULL CHECK (length(btrim(reason)) > 0),
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'declined', 'excused')),
    requested_at timestamptz NOT NULL DEFAULT now(),
    decided_by uuid REFERENCES users(id) ON DELETE RESTRICT,
    decided_at timestamptz,
    CONSTRAINT feedback_skips_decision_fields CHECK (
        (status IN ('pending') AND decided_by IS NULL AND decided_at IS NULL)
        OR (status <> 'pending' AND decided_by IS NOT NULL AND decided_at IS NOT NULL)
    )
);
CREATE UNIQUE INDEX feedback_skips_one_pending_interview_uq
    ON feedback_skips (interview_id) WHERE status = 'pending';
CREATE INDEX feedback_skips_asked_by_idx ON feedback_skips (asked_by);
CREATE INDEX feedback_skips_decided_by_idx ON feedback_skips (decided_by);
CREATE INDEX feedback_skips_interview_idx ON feedback_skips (interview_id);

CREATE TABLE feedback_access (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    feedback_id uuid NOT NULL REFERENCES feedback(id) ON DELETE CASCADE,
    manager_id uuid NOT NULL REFERENCES employees(id) ON DELETE RESTRICT,
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'granted', 'declined', 'withdrawn')),
    requested_at timestamptz NOT NULL DEFAULT now(),
    decided_by uuid REFERENCES users(id) ON DELETE RESTRICT,
    decided_at timestamptz,
    CONSTRAINT feedback_access_one_manager UNIQUE (feedback_id, manager_id)
);
CREATE INDEX feedback_access_manager_status_idx ON feedback_access (manager_id, status);
CREATE INDEX feedback_access_decided_by_idx ON feedback_access (decided_by);

CREATE TABLE email_templates (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    key text NOT NULL UNIQUE,
    name text NOT NULL,
    subject text NOT NULL,
    body text NOT NULL,
    is_active boolean NOT NULL DEFAULT true,
    updated_by uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX email_templates_updated_by_idx ON email_templates (updated_by);

CREATE TABLE email_outbox (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    dedupe_key text NOT NULL UNIQUE,
    application_id uuid REFERENCES applications(id) ON DELETE CASCADE,
    created_by uuid REFERENCES users(id) ON DELETE RESTRICT,
    channel text NOT NULL CHECK (channel IN ('email', 'slack')),
    to_email text NOT NULL,
    cc_emails jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(cc_emails) = 'array'),
    template_id uuid REFERENCES email_templates(id) ON DELETE SET NULL,
    subject text NOT NULL,
    body text NOT NULL,
    data jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(data) = 'object'),
    status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'sent', 'failed')),
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    last_error text,
    created_at timestamptz NOT NULL DEFAULT now(),
    sent_at timestamptz,
    CONSTRAINT email_outbox_sent_at_matches_status CHECK ((status = 'sent') = (sent_at IS NOT NULL))
);
CREATE INDEX email_outbox_pending_idx ON email_outbox (status, created_at) WHERE status IN ('queued', 'failed');
CREATE INDEX email_outbox_application_idx ON email_outbox (application_id);
CREATE INDEX email_outbox_created_by_idx ON email_outbox (created_by);
CREATE INDEX email_outbox_template_idx ON email_outbox (template_id);

CREATE TABLE audit_events (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    actor_id uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    action text NOT NULL,
    entity text NOT NULL,
    entity_id text NOT NULL,
    old_value jsonb,
    new_value jsonb,
    at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX audit_events_entity_time_idx ON audit_events (entity, entity_id, at DESC);
CREATE INDEX audit_events_actor_time_idx ON audit_events (actor_id, at DESC);

CREATE TABLE settings (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    singleton boolean NOT NULL DEFAULT true UNIQUE CHECK (singleton),
    screening_call boolean NOT NULL DEFAULT true,
    feedback_required boolean NOT NULL DEFAULT true,
    skip_needs_approval boolean NOT NULL DEFAULT true,
    reminder_time time NOT NULL DEFAULT '09:00',
    review_hours integer NOT NULL DEFAULT 24 CHECK (review_hours > 0),
    main_reviewer_id uuid REFERENCES employees(id) ON DELETE RESTRICT,
    helper_reviewer_id uuid REFERENCES employees(id) ON DELETE RESTRICT,
    leave_days_per_quarter integer NOT NULL DEFAULT 7 CHECK (leave_days_per_quarter >= 0),
    leave_carry_limit integer NOT NULL DEFAULT 14 CHECK (leave_carry_limit >= 0),
    escalate_after_days integer NOT NULL DEFAULT 2 CHECK (escalate_after_days > 0),
    updated_by uuid REFERENCES users(id) ON DELETE RESTRICT,
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT settings_reviewers_differ CHECK (
        main_reviewer_id IS NULL OR helper_reviewer_id IS NULL OR main_reviewer_id <> helper_reviewer_id
    )
);
CREATE INDEX settings_main_reviewer_idx ON settings (main_reviewer_id);
CREATE INDEX settings_helper_reviewer_idx ON settings (helper_reviewer_id);
CREATE INDEX settings_updated_by_idx ON settings (updated_by);

CREATE TABLE interview_rounds (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    "position" integer NOT NULL UNIQUE CHECK ("position" BETWEEN 1 AND 6),
    name text NOT NULL,
    questions jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(questions) = 'array'),
    updated_by uuid REFERENCES users(id) ON DELETE RESTRICT,
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX interview_rounds_updated_by_idx ON interview_rounds (updated_by);

CREATE TABLE notifications (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind text NOT NULL,
    title text NOT NULL,
    link text NOT NULL,
    read_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX notifications_user_unread_idx ON notifications (user_id, read_at, created_at DESC);

CREATE TABLE holidays (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    day date NOT NULL UNIQUE,
    name text NOT NULL
);

CREATE TABLE leave_requests (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    employee_id uuid NOT NULL REFERENCES employees(id) ON DELETE RESTRICT,
    from_day date NOT NULL,
    to_day date NOT NULL,
    days numeric(6, 2) NOT NULL CHECK (days > 0),
    reason text NOT NULL,
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected', 'cancelled')),
    approver_id uuid NOT NULL REFERENCES employees(id) ON DELETE RESTRICT,
    escalated_at timestamptz,
    decided_by uuid REFERENCES users(id) ON DELETE RESTRICT,
    decision_note text,
    requested_at timestamptz NOT NULL DEFAULT now(),
    decided_at timestamptz,
    CONSTRAINT leave_requests_valid_period CHECK (to_day >= from_day),
    CONSTRAINT leave_requests_not_self_approved CHECK (approver_id <> employee_id),
    CONSTRAINT leave_requests_decision_fields CHECK (
        (status = 'pending' AND decided_at IS NULL AND decided_by IS NULL)
        OR (status IN ('approved', 'rejected') AND decided_at IS NOT NULL AND decided_by IS NOT NULL)
        OR status = 'cancelled'
    )
);
CREATE INDEX leave_requests_approver_status_idx ON leave_requests (approver_id, status);
CREATE INDEX leave_requests_employee_from_day_idx ON leave_requests (employee_id, from_day);
CREATE INDEX leave_requests_decided_by_idx ON leave_requests (decided_by);

CREATE TABLE leave_request_cc (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    leave_request_id uuid NOT NULL REFERENCES leave_requests(id) ON DELETE CASCADE,
    employee_id uuid NOT NULL REFERENCES employees(id) ON DELETE RESTRICT,
    CONSTRAINT leave_request_cc_one_person UNIQUE (leave_request_id, employee_id)
);
CREATE INDEX leave_request_cc_employee_idx ON leave_request_cc (employee_id);

CREATE TABLE leave_entries (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    employee_id uuid NOT NULL REFERENCES employees(id) ON DELETE RESTRICT,
    days numeric(7, 2) NOT NULL CHECK (days <> 0),
    kind text NOT NULL CHECK (kind IN ('quarter_credit', 'leave_taken', 'year_end_expiry', 'correction')),
    period text,
    request_id uuid REFERENCES leave_requests(id) ON DELETE RESTRICT,
    note text,
    created_by uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT leave_entries_period_shape CHECK (
        (kind = 'quarter_credit' AND period IS NOT NULL AND period ~ '^[0-9]{4}-Q[1-4]$')
        OR (kind = 'year_end_expiry' AND period IS NOT NULL AND period ~ '^[0-9]{4}$')
        OR (kind IN ('leave_taken', 'correction') AND period IS NULL)
    ),
    CONSTRAINT leave_entries_sign_matches_kind CHECK (
        (kind = 'quarter_credit' AND days > 0)
        OR (kind IN ('leave_taken', 'year_end_expiry') AND days < 0)
        OR kind = 'correction'
    )
);
CREATE UNIQUE INDEX leave_entries_one_credit_per_period_uq
    ON leave_entries (employee_id, period) WHERE kind = 'quarter_credit';
CREATE UNIQUE INDEX leave_entries_one_expiry_per_year_uq
    ON leave_entries (employee_id, period) WHERE kind = 'year_end_expiry';
CREATE INDEX leave_entries_employee_time_idx ON leave_entries (employee_id, created_at DESC);
CREATE INDEX leave_entries_request_idx ON leave_entries (request_id);
CREATE INDEX leave_entries_created_by_idx ON leave_entries (created_by);

-- Seed fixed permission keys. Default roles are starting grants, and per-user rows remain authoritative.
INSERT INTO permissions (key, name, description, default_roles) VALUES
    ('jobs.manage', 'Manage jobs', 'Create and post jobs', '["hr", "admin", "super_admin"]'),
    ('candidates.manage', 'Manage candidates', 'See all candidates, move stages, import, and send rejection emails', '["hr", "admin", "super_admin"]'),
    ('reviews.assign', 'Assign reviews', 'Assign applications to reviewers', '["hr", "admin", "super_admin"]'),
    ('reviews.do', 'Review candidates', 'Review assigned applications', '["super_admin"]'),
    ('interviews.schedule', 'Schedule interviews', 'Book, move, and cancel interviews', '["hr", "admin", "super_admin"]'),
    ('interviews.take', 'Interview candidates', 'Take part in interview panels', '["super_admin"]'),
    ('calls.log', 'Log screening calls', 'Make and log screening calls', '["hr"]'),
    ('pay.view', 'View pay details', 'Read pay and screening call details', '["hr", "super_admin"]'),
    ('feedback.confidential', 'Manage confidential feedback', 'Read confidential feedback and manage manager access', '["hr", "admin", "super_admin"]'),
    ('forms.edit', 'Edit feedback forms', 'Edit interview feedback questions', '["hr", "admin", "super_admin"]'),
    ('templates.edit', 'Edit email templates', 'Edit reusable email wording', '["admin", "super_admin"]'),
    ('people.manage', 'Manage people', 'Add people, edit teams, and deactivate accounts', '["admin", "super_admin"]'),
    ('leave.manage', 'Manage leave', 'Manage holidays, corrections, and escalated leave', '["hr", "super_admin"]');

-- Exactly one settings row exists from the initial schema. Only the super admin can edit it.
INSERT INTO settings (singleton) VALUES (true);

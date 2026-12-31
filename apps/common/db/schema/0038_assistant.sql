-- Ask Sarthi. "ai.use" only opens the assistant: everything it reads or changes needs what the page needs.
INSERT INTO permissions (key, name, description, default_roles) VALUES
    ('ai.use', 'Use the assistant', 'Ask Sarthi. It gives no access of its own', '["employee", "hr", "admin", "super_admin"]'),
    ('ai.manage', 'See assistant usage', 'How often the assistant is used, never what people ask', '["super_admin"]');
INSERT INTO user_permissions (user_id, permission_id, granted_by)
SELECT u.id, p.id, COALESCE((SELECT id FROM users WHERE role = 'super_admin' ORDER BY is_active DESC, id LIMIT 1), u.id)
FROM users AS u CROSS JOIN permissions AS p
WHERE p.key IN ('ai.use', 'ai.manage') AND p.default_roles ? u.role
ON CONFLICT (user_id, permission_id) DO NOTHING;
INSERT INTO role_permissions (role_id, permission_id)
SELECT r.id, p.id FROM roles AS r CROSS JOIN permissions AS p WHERE p.key = 'ai.use';

CREATE TABLE ai_conversations (
    id uuid PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title_enc text NOT NULL,
    -- What the person could do then. When one of these is gone, the conversation goes too.
    permissions text[] NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ai_conversations_user_idx ON ai_conversations (user_id, updated_at DESC);
CREATE INDEX ai_conversations_updated_idx ON ai_conversations (updated_at);

CREATE TABLE ai_messages (
    id uuid PRIMARY KEY,
    conversation_id uuid NOT NULL REFERENCES ai_conversations(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    seq bigint GENERATED ALWAYS AS IDENTITY,
    role text NOT NULL CHECK (role IN ('user', 'assistant')),
    body_enc text NOT NULL,
    helpful boolean,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ai_messages_conversation_idx ON ai_messages (conversation_id, seq);
CREATE INDEX ai_messages_user_idx ON ai_messages (user_id, created_at);

-- A task that is being filled in. Nothing happens until its owner confirms the version that was on the screen.
CREATE TABLE ai_drafts (
    id uuid PRIMARY KEY,
    conversation_id uuid REFERENCES ai_conversations(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    task text NOT NULL,
    values_enc text NOT NULL,
    version integer NOT NULL DEFAULT 1,
    status text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'done', 'cancelled')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ai_drafts_conversation_idx ON ai_drafts (conversation_id);
CREATE INDEX ai_drafts_user_idx ON ai_drafts (user_id, updated_at DESC);

-- What the assistant looked up or did for whom. Never what was asked or answered.
CREATE TABLE ai_tool_calls (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    tool text NOT NULL,
    outcome text NOT NULL CHECK (outcome IN ('ok', 'refused', 'failed')),
    record_id uuid,
    at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ai_tool_calls_at_idx ON ai_tool_calls (at);
CREATE INDEX ai_tool_calls_user_idx ON ai_tool_calls (user_id);

CREATE TABLE ai_usage (
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    day date NOT NULL,
    questions integer NOT NULL DEFAULT 0,
    -- The questions of the last minute. Counted here, because messages go when a new conversation starts.
    minute_from timestamptz NOT NULL DEFAULT now(),
    minute_questions integer NOT NULL DEFAULT 0,
    input_tokens bigint NOT NULL DEFAULT 0,
    output_tokens bigint NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, day)
);
CREATE INDEX ai_usage_day_idx ON ai_usage (day);

ALTER TABLE ai_conversations ENABLE ROW LEVEL SECURITY;
ALTER TABLE ai_messages ENABLE ROW LEVEL SECURITY;
ALTER TABLE ai_drafts ENABLE ROW LEVEL SECURITY;
ALTER TABLE ai_tool_calls ENABLE ROW LEVEL SECURITY;
ALTER TABLE ai_usage ENABLE ROW LEVEL SECURITY;
-- Only the owner, also not a super admin.
CREATE POLICY ai_conversations_own ON ai_conversations USING (user_id = (SELECT app_user_id())) WITH CHECK (user_id = (SELECT app_user_id()));
CREATE POLICY ai_messages_own ON ai_messages USING (user_id = (SELECT app_user_id())) WITH CHECK (user_id = (SELECT app_user_id()));
CREATE POLICY ai_drafts_own ON ai_drafts USING (user_id = (SELECT app_user_id())) WITH CHECK (user_id = (SELECT app_user_id()));
CREATE POLICY ai_tool_calls_add ON ai_tool_calls FOR INSERT WITH CHECK (user_id = (SELECT app_user_id()));
CREATE POLICY ai_tool_calls_read ON ai_tool_calls FOR SELECT USING ((SELECT app_has_permission('ai.manage')));
CREATE POLICY ai_usage_own ON ai_usage USING (user_id = (SELECT app_user_id())) WITH CHECK (user_id = (SELECT app_user_id()));
CREATE POLICY ai_usage_read ON ai_usage FOR SELECT USING ((SELECT app_has_permission('ai.manage')));

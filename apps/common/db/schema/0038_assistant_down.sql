-- Removes every conversation.
DROP TABLE ai_usage, ai_tool_calls, ai_drafts, ai_messages, ai_conversations;
DELETE FROM role_permissions WHERE permission_id IN (SELECT id FROM permissions WHERE key IN ('ai.use', 'ai.manage'));
DELETE FROM user_permissions WHERE permission_id IN (SELECT id FROM permissions WHERE key IN ('ai.use', 'ai.manage'));
DELETE FROM permissions WHERE key IN ('ai.use', 'ai.manage');

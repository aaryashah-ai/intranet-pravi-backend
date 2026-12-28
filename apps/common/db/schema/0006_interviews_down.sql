DO $$ BEGIN
 IF EXISTS (SELECT 1 FROM interview_changes) OR EXISTS (SELECT 1 FROM feedback_questions_extra)
    OR EXISTS (SELECT 1 FROM feedback_skips WHERE decision_reason IS NOT NULL)
    OR EXISTS (SELECT 1 FROM interviews WHERE form_snapshot<>'[]'::jsonb OR revision<>1 OR integration_status<>'pending') THEN
  RAISE EXCEPTION 'Cannot discard interview scheduling or additional answer history';
 END IF;
END $$;
DROP TABLE feedback_questions_extra;
DROP TABLE interview_changes;
ALTER TABLE feedback_skips DROP COLUMN decision_reason;
ALTER TABLE interviews DROP COLUMN integration_status, DROP COLUMN revision, DROP COLUMN feedback_required, DROP COLUMN form_snapshot;

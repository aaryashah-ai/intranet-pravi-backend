-- Feedback with the third verdict stays as it is.
ALTER TABLE feedback DROP CONSTRAINT feedback_result_check,
    ADD CONSTRAINT feedback_result_check CHECK (result IN ('cleared', 'rejected')) NOT VALID;

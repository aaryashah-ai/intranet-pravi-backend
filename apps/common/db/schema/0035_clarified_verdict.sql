-- A third verdict, for an interviewer who is not sure. HR decides, as after every round.
ALTER TABLE feedback DROP CONSTRAINT feedback_result_check,
    ADD CONSTRAINT feedback_result_check CHECK (result IN ('cleared', 'rejected', 'clarified'));

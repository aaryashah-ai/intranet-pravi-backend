-- The totals stay. How they were split is lost.
ALTER TABLE screening_calls DROP COLUMN expected_pay_variable_enc, DROP COLUMN expected_pay_variable,
    DROP COLUMN current_pay_variable_enc, DROP COLUMN current_pay_variable;

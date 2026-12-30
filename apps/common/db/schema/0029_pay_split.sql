-- HR may note how much of a pay figure is variable. Fixed is the rest, so the two always add up to the total.
-- As with the other encrypted fields, only the encrypted columns are ever filled.
ALTER TABLE screening_calls
    ADD COLUMN current_pay_variable integer CHECK (current_pay_variable IS NULL), ADD COLUMN current_pay_variable_enc text,
    ADD COLUMN expected_pay_variable integer CHECK (expected_pay_variable IS NULL), ADD COLUMN expected_pay_variable_enc text;

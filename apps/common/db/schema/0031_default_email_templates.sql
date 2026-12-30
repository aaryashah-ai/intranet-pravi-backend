-- Wording that ships with the system. Nobody has edited it yet, so it has no editor.
ALTER TABLE email_templates ALTER COLUMN updated_by DROP NOT NULL;

INSERT INTO email_templates (key, name, subject, body) VALUES
('candidate_rejection_next_round', 'Not selected for the next round', 'Update on your application for {{ job_title }}',
 E'Dear Candidate,\n\nThank you for your interest in Pravi Research and for taking the time to participate in our interview process.\n\nWe regret to inform you that your profile has not been shortlisted for the next round of the interview process.\n\nWe appreciate your time and interest in our organisation and wish you all the best in your future endeavours.\n\nRegards,\nHR Team\nPravi Research'),
('candidate_on_hold_default', 'Profile on hold', 'Update on your application for {{ job_title }}',
 E'Dear Candidate,\n\nThank you for your interest in Pravi Research and for participating in our interview process.\n\nWe would like to inform you that your profile has currently been kept on hold. We will get in touch with you in case there are any further updates regarding your candidature.\n\nWe appreciate your patience and understanding.\n\nRegards,\nHR Team\nPravi Research')
ON CONFLICT (key) DO NOTHING;

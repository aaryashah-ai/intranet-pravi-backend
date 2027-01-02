CREATE TEMPORARY TABLE renamed (area text, name text, words text);
INSERT INTO renamed (area, name, words) VALUES
    ('people', 'People', 'people'),
    ('personal_details', 'Personal Details', 'personal details'),
    ('user_roles', 'Roles of People', 'roles of people'),
    ('joiner_verification', 'Joiner Verification', 'joiner verification'),
    ('leave_requests', 'Leave Requests of Everyone', 'leave requests of everyone'),
    ('leave_approvals', 'Leave Approvals', 'leave approvals'),
    ('leave_balances', 'Leave Balances', 'leave balances'),
    ('candidates', 'Candidates', 'candidates'),
    ('offers', 'Offers', 'offers'),
    ('review_assignments', 'Review Assignments', 'review assignments'),
    ('my_reviews', 'My Reviews', 'my reviews'),
    ('interviews', 'Interviews', 'interviews'),
    ('my_interview_feedback', 'My Interview Feedback', 'my interview feedback'),
    ('calls', 'Pay and Screening Calls', 'pay and screening calls'),
    ('confidential_feedback', 'Confidential Feedback', 'confidential feedback'),
    ('feedback_forms', 'Feedback Forms', 'feedback forms'),
    ('assistant', 'My Assistant', 'my assistant'),
    ('assistant_usage', 'Assistant Usage', 'assistant usage');

UPDATE permission_areas AS a SET name = r.name FROM renamed AS r WHERE a.key = r.area;
UPDATE permissions AS p SET name = split_part(p.name, ': ', 1) || ': ' || r.words FROM renamed AS r WHERE p.area = r.area;
DROP TABLE renamed;
UPDATE permissions SET description = '' WHERE NOT is_old;

from apps.common.db.queries import execute, fetch_one


def candidate_exists(email):
    return fetch_one('SELECT id FROM candidates WHERE lower(email)=%s', (email,)) is not None


def insert_candidate(values, delete_after):
    return fetch_one("""INSERT INTO candidates (full_name,email,phone,city,experience_years,notice_period_days,
        class_10,class_12,degree,masters,delete_after) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT (lower(email)) DO NOTHING RETURNING id""",
        (*(values.get(key) for key in ('full_name','email','phone','city','experience_years','notice_period_days',
                                      'class_10','class_12','degree','masters')), delete_after))


def insert_application(candidate_id, job_id, actor_id):
    application = fetch_one("INSERT INTO applications (candidate_id,job_id,channel,stage) VALUES (%s,%s,'import','on_hold') RETURNING id",
                            (candidate_id, job_id))
    execute("INSERT INTO stage_events (application_id,to_stage,changed_by) VALUES (%s,'on_hold',%s)", (application['id'], actor_id))
    return application['id']

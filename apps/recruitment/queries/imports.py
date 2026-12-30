from apps.common.db.queries import execute, fetch_one


def insert_application(candidate_id, job_id, actor_id):
    application = fetch_one("INSERT INTO applications (candidate_id,job_id,channel) VALUES (%s,%s,'import') RETURNING id",
                            (candidate_id, job_id))
    execute("INSERT INTO stage_events (application_id,to_stage,changed_by) VALUES (%s,'applied',%s)", (application['id'], actor_id))
    return application['id']

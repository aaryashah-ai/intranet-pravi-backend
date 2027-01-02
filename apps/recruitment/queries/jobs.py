from apps.common.db.queries import execute, fetch_all, fetch_one

SELECT = """SELECT j.*, d.name AS department_name,
    (SELECT COUNT(*) FROM applications a WHERE a.job_id = j.id) AS candidate_count
    FROM jobs j JOIN departments d ON d.id = j.department_id """
PUBLIC_SELECT = """SELECT j.slug, j.title, j.location, j.description, d.name AS department_name
    FROM jobs j JOIN departments d ON d.id = j.department_id """
PUBLISHED = """j.status = 'open' AND d.is_active AND EXISTS (
    SELECT 1 FROM job_channels jc WHERE jc.job_id = j.id AND jc.status = 'live'
    AND jc.platform = 'career_page')"""


def get(job_id):
    return fetch_one(SELECT + ' WHERE j.id = %s', (job_id,))


def department(department_id):
    return fetch_one('SELECT is_active FROM departments WHERE id=%s', (department_id,))


def current_employee(employee_id, today):
    return fetch_one("""SELECT e.id FROM employees e JOIN users u ON u.id=e.user_id
        WHERE e.id=%s AND u.is_active AND e.joined_on<=%s AND (e.left_on IS NULL OR e.left_on>%s)""",
        (employee_id, today, today))


def hr_owner(user_id):
    return fetch_one("""SELECT u.id FROM users u WHERE u.id=%s AND u.is_active AND EXISTS (
        SELECT 1 FROM user_permissions up JOIN permissions p ON p.id=up.permission_id
        WHERE up.user_id=u.id AND p.key='candidates.update')""", (user_id,))


def last_version(first_id):
    return fetch_one('SELECT MAX(version_no) AS n FROM jobs WHERE id=%s OR version_of=%s', (first_id, first_id))['n']


def page(*, status, department_id, search, limit, offset):
    where = """ WHERE (%s::text IS NULL OR j.status = %s)
        AND (%s::uuid IS NULL OR j.department_id = %s)
        AND (%s = '' OR strpos(lower(j.title), lower(%s)) > 0)"""
    params = (status, status, department_id, department_id, search, search)
    total = fetch_one('SELECT COUNT(*) AS n FROM jobs j' + where, params)['n']
    rows = fetch_all(SELECT + where + ' ORDER BY j.created_at DESC, j.id LIMIT %s OFFSET %s', (*params, limit, offset))
    return dict(items=rows, total=total, limit=limit, offset=offset)


def public_page(limit, offset):
    total = fetch_one('SELECT COUNT(*) AS n FROM jobs j JOIN departments d ON d.id=j.department_id WHERE ' + PUBLISHED)['n']
    rows = fetch_all(PUBLIC_SELECT + ' WHERE ' + PUBLISHED + ' ORDER BY j.created_at DESC, j.id LIMIT %s OFFSET %s', (limit, offset))
    return dict(items=rows, total=total, limit=limit, offset=offset)


def public_get(slug, tracking_code=None):
    if tracking_code is None:
        return fetch_one(PUBLIC_SELECT + ' WHERE j.slug=%s AND ' + PUBLISHED, (slug,))
    return fetch_one(PUBLIC_SELECT + """ WHERE j.slug=%s AND j.status='open' AND d.is_active
        AND EXISTS (SELECT 1 FROM job_channels jc WHERE jc.job_id=j.id
            AND jc.tracking_code=%s AND jc.status='live')""", (slug, tracking_code))


def create(actor_id, values):
    return fetch_one("""INSERT INTO jobs (slug,title,department_id,location,description,
        hiring_manager_id,hr_owner_id,version_of,version_no,status,created_by,opened_at,closed_at)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,CASE WHEN %s='open' THEN now() END,CASE WHEN %s='closed' THEN now() END) RETURNING id""",
        (values['slug'], values['title'], values['department_id'], values['location'], values['description'],
         values.get('hiring_manager_id'), values.get('hr_owner_id'), values.get('version_of'), values.get('version_no', 1),
         values['status'], actor_id, values['status'], values['status']))['id']


def update(job_id, values):
    execute("""UPDATE jobs SET title=%s,department_id=%s,location=%s,description=%s,
        hiring_manager_id=%s,hr_owner_id=%s,status=%s,
        opened_at=CASE WHEN %s='open' THEN COALESCE(opened_at,now()) ELSE opened_at END,
        closed_at=CASE WHEN %s='closed' THEN COALESCE(closed_at,now()) END WHERE id=%s""",
        (values['title'], values['department_id'], values['location'], values['description'],
         values['hiring_manager_id'], values['hr_owner_id'], values['status'], values['status'],
         values['status'], job_id))


def channels(job_id):
    rows = fetch_all('SELECT * FROM job_channels WHERE job_id=%s ORDER BY platform', (job_id,))
    slug = fetch_one('SELECT slug FROM jobs WHERE id=%s', (job_id,))['slug']
    for row in rows:
        row['application_path'] = f"/careers/{slug}?tracking_code={row['tracking_code']}"
    return rows


def all_channels():
    return fetch_all("""SELECT jc.*,'/careers/' || j.slug || '?tracking_code=' || jc.tracking_code AS application_path
        FROM job_channels jc JOIN jobs j ON j.id=jc.job_id ORDER BY jc.job_id,jc.platform""")


def channels_to_post(limit, offset):
    # Only an open job in an active department can be posted.
    where = """ FROM job_channels jc JOIN jobs j ON j.id=jc.job_id JOIN departments d ON d.id=j.department_id
        WHERE jc.status='to_post' AND j.status='open' AND d.is_active"""
    total = fetch_one('SELECT COUNT(*) AS n' + where)['n']
    items = fetch_all("""SELECT jc.id,jc.job_id,j.title AS job_title,jc.platform,
        '/careers/' || j.slug || '?tracking_code=' || jc.tracking_code AS application_path""" + where
        + ' ORDER BY j.created_at,j.id,jc.platform LIMIT %s OFFSET %s', (limit, offset))
    return dict(items=items, total=total, limit=limit, offset=offset)


def add_channel(job_id, platform, code):
    execute('INSERT INTO job_channels (job_id,platform,tracking_code) VALUES (%s,%s,%s)', (job_id, platform, code))


def update_channel(job_id, platform, status, posting_url, actor_id):
    return fetch_one("""UPDATE job_channels SET status=%s,posting_url=%s,
        posted_by=CASE WHEN %s='live' THEN COALESCE(posted_by,%s) ELSE posted_by END,
        posted_at=CASE WHEN %s='live' THEN COALESCE(posted_at,now()) ELSE posted_at END
        WHERE job_id=%s AND platform=%s RETURNING id""",
        (status, posting_url, status, actor_id, status, job_id, platform))

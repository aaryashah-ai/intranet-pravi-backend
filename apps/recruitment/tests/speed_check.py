"""Measure recruitment pages with 100 jobs and 10,000 made-up candidates. Not part of the normal tests:

    pytest apps/recruitment/tests/speed_check.py -s

It uses only the temporary test database, which is rolled back afterwards.
"""
from statistics import median
from time import perf_counter
from uuid import uuid4

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.common.db.queries import execute, fetch_one
from apps.common.security.fields import CANDIDATES
from apps.common.tests.test_authentication import create_user, login_session

pytestmark = pytest.mark.django_db
LIMIT_MS = 500
JOBS, CANDIDATE_COUNT = 100, 10_000


@pytest.fixture
def busy_office(client, settings):
    settings.GOOGLE_ALLOWED_DOMAINS = ('example.test',)
    owner = create_user(role='super_admin', permissions=(
        'jobs.manage', 'candidates.manage', 'reviews.do', 'reviews.assign', 'pay.view', 'interviews.take'))
    reviewer = create_user(role='employee', permissions=('reviews.do', 'interviews.take'))
    login_session(client, owner)
    department = fetch_one("INSERT INTO departments (name) VALUES ('Speed') RETURNING id")['id']
    employee = fetch_one("""INSERT INTO employees (user_id,job_title,joined_on,phone,address)
        VALUES (%s,'Engineer','2020-01-01','x','x') RETURNING id""", (reviewer,))['id']
    execute("""INSERT INTO jobs (slug,title,department_id,location,description,status,created_by)
        SELECT 'speed-'||n,'Job '||n,%s,'Ahmedabad',repeat('text ',400),'open',%s FROM generate_series(1,%s) n""",
        (department, owner, JOBS))
    execute("""INSERT INTO job_channels (job_id,platform,tracking_code,status,posted_by,posted_at)
        SELECT id,'career_page',slug,'live',%s,now() FROM jobs""", (owner,))
    # Every value has the real encrypted form, so reading a page includes the cost of decrypting it.
    rows = []
    for number in range(CANDIDATE_COUNT):
        candidate_id = uuid4()
        sealed = CANDIDATES.seal(candidate_id, {'email': f'person{number}@speed.test', 'phone': f'+91 {number:010}'})
        rows.append((candidate_id, f'Person {number}', number, *sealed.values()))
    with connection.cursor() as cursor:
        cursor.executemany(f"""INSERT INTO candidates (id,full_name,delete_after,{','.join(sealed)})
            VALUES (%s,%s,current_date+(%s-5000),{','.join(['%s'] * len(sealed))})""", rows)
    execute("""INSERT INTO applications (candidate_id,job_id,channel,step,left_step,applied_at)
        SELECT c.id,j.id,'career_page',(ARRAY['applied','shortlist_pending','screening_pending','rejected','withdrawn'])[1+c.n%%5],
            CASE WHEN c.n%%5>2 THEN 'applied' END,
            now()-c.n*interval '1 minute'
        FROM (SELECT id,row_number() OVER (ORDER BY id) AS n FROM candidates) c
        JOIN (SELECT id,row_number() OVER (ORDER BY id) AS n FROM jobs) j ON j.n=1+c.n/5%%%s""", (JOBS,))
    execute("""INSERT INTO reviews (application_id,reviewer_id,assigned_by,batch_id,due_at)
        SELECT id,%s,%s,gen_random_uuid(),now()+interval '2 days' FROM applications WHERE step='shortlist_pending'""",
        (employee, owner))
    execute('ANALYZE')
    return owner, reviewer


def test_pages_stay_fast(busy_office, client):
    owner, reviewer = busy_office
    recruitment = '/api/v1/recruitment/'
    application = fetch_one("SELECT id FROM applications WHERE step='shortlist_pending' LIMIT 1")['id']
    pages = [
        (owner, recruitment + 'jobs/?limit=100'), (owner, recruitment + 'applications/?limit=100'), (owner, recruitment + 'todo/'), (reviewer, recruitment + 'todo/'),
        (owner, recruitment + 'applications/?limit=100&offset=9900'), (owner, recruitment + 'applications/?search=person%20999'),
        (owner, recruitment + 'applications/?search=person777@speed.test'), (owner, recruitment + 'applications/?step=rejected'),
        (owner, recruitment + f'applications/{application}/'), (owner, recruitment + 'retention/'),
        (owner, '/api/v1/pending-work/'), (owner, '/api/v1/careers/jobs/?limit=100'),
        (reviewer, recruitment + 'applications/?limit=100'), (reviewer, recruitment + 'reviews/mine/'),
        (reviewer, '/api/v1/pending-work/'),
    ]
    slow = []
    for user, path in pages:
        login_session(client, user)
        times = []
        for _ in range(5):
            started = perf_counter()
            response = client.get(path)
            times.append((perf_counter() - started) * 1000)
            assert response.status_code == 200, (path, response.content[:300])
        with CaptureQueriesContext(connection) as queries:
            client.get(path)
        name = ('reviewer ' if user == reviewer else '') + path.removeprefix('/api/v1/')
        print(f'{median(times):7.0f} ms {len(queries):3} queries {len(response.content) / 1024:6.0f} KB  {name}')
        if median(times) > LIMIT_MS:
            slow.append(name)
    assert not slow

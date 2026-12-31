"""The same work with the restricted database roles of a server. Superusers, as used by the other tests, ignore row-level security."""
import pytest

from apps.common.db.queries import execute, fetch_one
from apps.common.db.rls import onboarding_context, rls_context
from apps.common.tests.test_database_roles import become  # noqa: F401
from apps.onboarding.services import upkeep
from apps.onboarding.services.accounts import close_due, create_due
from .conftest import HR, Joiner, send, verify, welcome_page
from .test_live import did_not_join

pytestmark = pytest.mark.django_db


def seen(table):
    return fetch_one(f'SELECT COUNT(*) AS n FROM {table}')['n']


def signed_in(onboarding_id):
    """The Google identity is written with the rights of the owner, the rest happens with those of the website."""
    execute('RESET ROLE')
    joiner = Joiner(onboarding_id)
    execute('SET LOCAL ROLE pravi_app')
    return joiner


def test_practice_with_the_website_role(become, hr, begin, offered):  # noqa: F811
    offered(name='Another Person', email='another@mail.example')
    application = offered(step='accepted')
    become('pravi_app')
    started = begin(application=application)[1]['joiner']
    assert welcome_page(hr[1], started['id']).password().json()['password']
    joiner = signed_in(started['id'])
    joiner.fill()
    assert joiner.submit().status_code == 200
    detail = hr[1].get(f'/api/v1/recruitment/applications/{application}/').json()
    assert (detail['onboarding_id'], detail['onboarding_status']) == (started['id'], 'to_verify')
    file = next(row['files'][0] for row in hr[1].get(f"{HR}{started['id']}/").json()['answers'] if row['files'])
    assert hr[1].get(f"{HR}files/{file['id']}/").status_code == 200
    done = verify(hr[1], started['id'])
    assert done.status_code == 200, done.content
    assert joiner.client.get('/api/v1/people/employees/me/').json()['name'] == 'Ananya Rao'


def test_a_query_without_the_right_context_finds_nothing(become, hr, staff, begin):  # noqa: F811
    started = begin()[1]['joiner']
    other = begin(name='Vikram Shah', email='vikram@mail.example')[1]['joiner']
    Joiner(started['id']).fill()
    Joiner(other['id']).fill()
    manager, admin = staff(role='employee')[0], staff(role='admin')[0]
    total = seen('onboarding_answers')
    become('pravi_app')
    tables = ('onboarding_answers', 'onboarding_files', 'stored_files')
    assert [seen(table) for table in ('onboardings', *tables)] == [0, 0, 0, 0]
    with rls_context(manager.id):
        assert [seen(table) for table in ('onboardings', *tables)] == [0, 0, 0, 0]
    with rls_context(admin.id):  # Sees the status in the ATS, never an answer or a file.
        assert seen('onboardings') == 2 and [seen(table) for table in tables] == [0, 0, 0]
    with rls_context(hr[0].id):
        assert seen('onboarding_answers') == total
    with onboarding_context(started['id']):
        assert seen('onboardings') == 1 and 0 < seen('onboarding_answers') < total
        assert seen('stored_files') == seen('onboarding_files') > 0


def test_accounts_and_cleanup_with_the_jobs_role(become, live, hr, begin, offered):  # noqa: F811
    application = offered(step='accepted')
    become('pravi_app')
    started = begin(application=application)[1]['joiner']
    become('pravi_jobs')
    assert create_due() == (1, 0) and upkeep.remind() == 0 and upkeep.clean_up() == (0, 0)
    become('pravi_app')
    joiner = signed_in(started['id'])
    joiner.fill()
    assert joiner.submit().status_code == 200 and verify(hr[1], started['id']).status_code == 200
    did_not_join(hr[1], application)
    become('pravi_jobs')
    assert close_due() == 1
    become('pravi_app')
    assert hr[1].get(f"{HR}{started['id']}/").json()['status'] == 'stopped'

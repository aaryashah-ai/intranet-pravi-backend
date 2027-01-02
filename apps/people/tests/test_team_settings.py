"""Only a super admin changes the rules; everyone they apply to can read them."""
import json

import pytest

from apps.common import permissions as P
from apps.common.db.queries import execute, fetch_all
from apps.hrms.tests.test_protections import GRANT, browser
from apps.hrms.tests.test_team_visibility import org  # noqa: F401
from apps.hrms.tests.test_phase3_db import _make_user

pytestmark = pytest.mark.django_db
COMPANY = '/api/v1/people/team-settings/'


@pytest.fixture
def owner(org):  # noqa: F811
    user = _make_user(email='owner@example.test', name='Owner', role='super_admin')
    execute('INSERT INTO google_identities (user_id,subject,hosted_domain) VALUES (%s,%s,%s)',
            (user.id, str(user.id), 'example.test'))
    return user


@pytest.fixture
def team(org):  # noqa: F811
    return f"/api/v1/people/teams/{org['teams']['team']}/settings/"


def patch(user, url, **values):
    return browser(user).patch(url, data=json.dumps(values), content_type='application/json')


def events():
    return [(row['action'], json.loads(row['old_value']), json.loads(row['new_value'])) for row in fetch_all(
        "SELECT action,old_value::text,new_value::text FROM audit_events WHERE entity IN ('settings','team_settings') ORDER BY chain_seq")]


def test_team_value_replaces_the_company_value_and_null_returns_to_it(owner, team):
    changed = patch(owner, team, member_leave_view='details', leave_carry_limit=0).json()
    assert changed['member_leave_view'] == {'value': 'details', 'source': 'team', 'company_value': 'dates'}
    assert changed['leave_carry_limit'] == {'value': 0, 'source': 'team', 'company_value': None}
    assert changed['manager_leave_scope']['source'] == 'company'
    assert patch(owner, team, leave_carry_limit=None).json()['leave_carry_limit'] == {
        'value': None, 'source': 'company', 'company_value': None}
    patch(owner, team, member_leave_view='details')  # Nothing new, so nothing is recorded.
    assert events() == [
        ('team_settings.updated', {'member_leave_view': None, 'leave_carry_limit': None},
         {'member_leave_view': 'details', 'leave_carry_limit': 0}),
        ('team_settings.updated', {'leave_carry_limit': 0}, {'leave_carry_limit': None})]


def test_company_values_reach_teams_without_their_own(owner, team):
    assert patch(owner, COMPANY, leave_days=8, member_leave_view='today').json()['leave_days'] == 8
    assert browser(owner).get(COMPANY).json()['member_leave_view'] == 'today'
    assert browser(owner).get(team).json()['leave_days'] == {'value': 8, 'source': 'company', 'company_value': 8}
    assert patch(owner, COMPANY, leave_days=None).status_code == 400
    assert [event[0] for event in events()] == ['settings.updated']


def test_only_a_super_admin_can_change_values(org, team):  # noqa: F811
    admin = _make_user(email='admin@example.test', name='Admin', role='admin')
    execute('INSERT INTO google_identities (user_id,subject,hosted_domain) VALUES (%s,%s,%s)',
            (admin.id, str(admin.id), 'example.test'))
    for key in P.expand({'departments.manage'}):
        execute(GRANT, (admin.id, admin.id, key))
    for user in (admin, org['users']['hr'], org['users']['lead'], org['users']['ana']):
        for url in (team, COMPANY):
            assert patch(user, url, member_leave_view='details').status_code == 403
    assert browser(admin).get(team).status_code == 200
    assert events() == []


def test_people_the_rules_apply_to_can_read_them(org, team):  # noqa: F811
    allowed = {name for name, user in org['users'].items() if browser(user).get(team).status_code == 200}
    assert allowed == {'hr', 'lead', 'ana', 'ben'}
    assert browser(org['users']['outsider']).get(COMPANY).status_code == 200


@pytest.mark.parametrize('values', [
    {'member_leave_view': 'all'}, {'manager_leave_scope': 'company'}, {'leave_days': 121}, {'leave_days': True},
    {'leave_days': -1}, {'leave_carry_limit': 121}, {'escalate_after_days': 0}, {'leave_carry_limit': '5'},
    {'leave_carry_limit': True}, {'unknown': 1},
])
def test_values_outside_the_limits_are_refused(owner, team, values):
    assert patch(owner, team, **values).status_code == patch(owner, COMPANY, **values).status_code == 422


def test_unknown_team_is_not_found(owner, org):  # noqa: F811
    missing = f"/api/v1/people/teams/{org['ids']['ana']}/settings/"
    assert patch(owner, missing, leave_carry_limit=1).status_code == browser(owner).get(missing).status_code == 404

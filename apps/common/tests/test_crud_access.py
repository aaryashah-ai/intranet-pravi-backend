"""See, Add, Change and Remove are separate. See docs/CRUD_ACCESS_PLAN.md."""
import json
from uuid import uuid4

import pytest
from django.core.management import call_command
from django.test import Client

from apps.common import permissions as P
from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.services.accounts import needs
from apps.common.tests.test_authentication import create_user, login_session

pytestmark = pytest.mark.django_db
PEOPLE, HRMS, ATS, HR = '/api/v1/people', '/api/v1/hrms', '/api/v1/recruitment', '/api/v1/onboarding'
NOBODY = '00000000-0000-4000-8000-000000000001'


@pytest.fixture(autouse=True)
def company(settings):
    settings.GOOGLE_ALLOWED_DOMAINS = ('example.test',)


def with_needs(*keys):
    """These permissions and everything they need, as the screens tick them."""
    required, wanted = needs(), set(keys)
    while more := {need for key in wanted for need in required[key]} - wanted:
        wanted |= more
    return wanted


def person(*keys, role='employee'):
    """Exactly these permissions: no old ones, and nothing they need unless it is named."""
    user_id = create_user(role=role)
    for key in keys:
        execute("INSERT INTO user_permissions (user_id,permission_id,granted_by) SELECT %s,id,%s FROM permissions WHERE key=%s",
                (user_id, user_id, key))
    execute("INSERT INTO employees (user_id,job_title,joined_on,date_of_birth) VALUES (%s,'Tester','2020-01-01',NULL)", (user_id,))
    client = Client()
    login_session(client, user_id)
    client.user_id = user_id
    return client


def send(client, method, path, data=None):
    return getattr(client, method)(path, data=json.dumps(data or {}), content_type='application/json')


def employee_of(client):
    return fetch_one('SELECT id FROM employees WHERE user_id=%s', (client.user_id,))['id']


def test_the_code_and_the_database_name_the_same_permissions():
    rows = fetch_all('SELECT key, is_old, area, action, needs FROM permissions')
    assert {row['key'] for row in rows if not row['is_old']} == P.EVERY and len(P.EVERY) == 60
    assert {row['key'] for row in rows if row['is_old']} == P.OLD
    for row in (row for row in rows if not row['is_old']):
        assert row['key'] == f"{row['area']}.{row['action']}"
        assert set(row['needs']) <= P.EVERY
        # Adding, changing and removing always come with seeing, where there is something to see.
        if row['action'] != 'read' and f"{row['area']}.read" in P.EVERY:
            assert f"{row['area']}.read" in row['needs']


# One request for each tick. It must be refused with only See, and not be refused with the tick and what it needs.
ACTIONS = [
    (P.PEOPLE_CREATE, 'post', PEOPLE + '/users/', {'email': 'n@example.test', 'name': 'N', 'role': 'employee'}),
    (P.PEOPLE_DELETE, 'post', PEOPLE + '/users/{other}/deactivate/', {}),
    (P.ROLES_UPDATE, 'patch', PEOPLE + '/users/{other}/', {'role': 'hr'}),
    (P.DEPARTMENTS_CREATE, 'post', PEOPLE + '/departments/', {'name': 'Sales'}),
    (P.DEPARTMENTS_UPDATE, 'patch', PEOPLE + '/departments/{department}/', {'name': 'Renamed'}),
    (P.DEPARTMENTS_DELETE, 'patch', PEOPLE + '/departments/{department}/', {'is_active': False}),
    (P.HOLIDAYS_CREATE, 'post', HRMS + '/holidays', {'day': '{day}', 'name': 'Founding day'}),
    (P.HOLIDAYS_UPDATE, 'patch', HRMS + '/holidays/' + NOBODY, {'day': '{day}', 'name': 'Founding day'}),
    (P.HOLIDAYS_DELETE, 'delete', HRMS + '/holidays/' + NOBODY, None),
    (P.POLICY_UPDATE, 'patch', HRMS + '/leave/settings', {'leave_carry_limit': 3}),
    (P.LEAVE_TYPES_CREATE, 'post', HRMS + '/leave/types',
     {'name': 'Study', 'leave_days': 1, 'leave_every': 'year', 'leave_credit_day': 1, 'leave_carry_limit': 0, 'starts': 'next'}),
    (P.LEAVE_TYPES_DELETE, 'delete', HRMS + '/leave/types/' + NOBODY, None),
    (P.BALANCES_UPDATE, 'post', HRMS + '/leave/ledger/corrections', {'employee_id': '{employee}', 'days': 1, 'note': 'x'}),
    (P.JOBS_CREATE, 'post', ATS + '/jobs/', {'slug': 'x', 'title': 'X', 'department_id': '{department}', 'location': 'Pune',
                                             'description': 'Build', 'status': 'draft'}),
    (P.TEMPLATES_CREATE, 'post', ATS + '/email-templates/', {'key': 'offer_x', 'name': 'X', 'subject': 'S', 'body': 'B'}),
    (P.OFFERS_CREATE, 'post', ATS + '/applications/' + NOBODY + '/offer-calls/', {'request_id': NOBODY, 'outcome': 'no_answer'}),
    (P.OFFERS_UPDATE, 'post', ATS + '/applications/' + NOBODY + '/offer-answer/', {'request_id': NOBODY, 'answer': 'accepted'}),
    (P.ONBOARDING_FORMS_DELETE, 'delete', HR + '/forms/' + NOBODY + '/', None),
    (P.ONBOARDING_UPDATE, 'post', HR + '/' + NOBODY + '/send-back/', {}),
    (P.ONBOARDING_DELETE, 'post', HR + '/' + NOBODY + '/stop/', {}),
    (P.VERIFY_JOINERS, 'post', HR + '/' + NOBODY + '/verify/', {}),
]


@pytest.mark.parametrize('key, method, path, data', ACTIONS, ids=[row[0] for row in ACTIONS])
def test_each_tick_works_alone_and_seeing_is_not_enough(key, method, path, data):
    from apps.people.services.common import today
    other = person()
    values = {'other': other.user_id, 'employee': employee_of(other), 'day': str(today().replace(month=12, day=24)),
              'department': fetch_one("INSERT INTO departments (name) VALUES ('Engineering') RETURNING id")['id']}
    path = path.format(**values)
    if data is not None:
        data = {name: (value.format(**values) if isinstance(value, str) else value) for name, value in data.items()}
    required = with_needs(key)
    only_see = {need for need in required if need.endswith('.read')}
    refused = send(person(*only_see, role='hr'), method, path, data)
    assert refused.status_code == 403, refused.content
    allowed = send(person(*required, role='hr'), method, path, data)
    assert allowed.status_code != 403, allowed.content


def test_see_people_shows_no_personal_details_and_changing_them_needs_their_own_tick():
    other = person()
    execute("UPDATE employees SET left_on=NULL WHERE user_id=%s", (other.user_id,))
    path = f'{PEOPLE}/employees/{employee_of(other)}/'
    editor = person(*with_needs(P.PEOPLE_UPDATE))
    shown = editor.get(path).json()
    assert shown['private_hidden'] and shown['phone'] is None
    listed = {row['user_id']: row for row in editor.get(f'{PEOPLE}/employees/').json()['items']}
    assert listed[str(other.user_id)]['private_hidden'] and not listed[str(editor.user_id)]['private_hidden']
    assert send(editor, 'patch', path, {'job_title': 'Lead'}).status_code == 200
    assert send(editor, 'patch', path, {'phone': '+91 00000 00001'}).status_code == 403
    # The last working day ends their access, so it is removing them. Nothing of a mixed change is saved.
    assert send(editor, 'patch', path, {'job_title': 'Head', 'left_on': '2030-01-01'}).status_code == 403
    assert fetch_one('SELECT job_title FROM employees WHERE user_id=%s', (other.user_id,))['job_title'] == 'Lead'
    remover = person(*with_needs(P.PEOPLE_DELETE))
    assert send(remover, 'patch', path, {'left_on': '2030-01-01'}).status_code == 200
    trusted = person(*with_needs(P.PERSONAL_UPDATE))
    changed = send(trusted, 'patch', path, {'phone': '+91 00000 00001'})
    assert changed.status_code == 200 and changed.json()['phone'] and not changed.json()['private_hidden']


def test_nobody_climbs_higher_than_what_they_were_given():
    other = person()
    editor = person(*with_needs(P.PEOPLE_CREATE, P.PEOPLE_UPDATE))
    assert send(editor, 'patch', f'{PEOPLE}/users/{other.user_id}/', {'role': 'hr'}).status_code == 403
    assert send(editor, 'post', PEOPLE + '/users/', {'email': 'h@example.test', 'name': 'H', 'role': 'hr'}).status_code == 403
    assert send(editor, 'post', PEOPLE + '/users/', {'email': 'e@example.test', 'name': 'E', 'role': 'employee'}).status_code == 201
    giver = person(*with_needs(P.ROLES_UPDATE))
    assert send(giver, 'patch', f'{PEOPLE}/users/{other.user_id}/', {'role': 'hr'}).status_code == 403  # Not without HR or admin.
    boss = person(role='super_admin')
    assert send(giver, 'patch', f'{PEOPLE}/users/{boss.user_id}/', {'name': 'X'}).status_code == 403


def test_closing_a_job_is_removing_it():
    department = fetch_one("INSERT INTO departments (name) VALUES ('Engineering') RETURNING id")['id']
    maker = person(*with_needs(P.JOBS_CREATE))
    job = send(maker, 'post', ATS + '/jobs/', {'slug': 'x', 'title': 'X', 'department_id': str(department), 'location': 'Pune',
                                               'description': 'Build', 'status': 'draft'}).json()
    path = f"{ATS}/jobs/{job['id']}/"
    editor = person(*with_needs(P.JOBS_UPDATE))
    assert send(editor, 'patch', path, {'title': 'Y'}).status_code == 200
    assert send(editor, 'patch', path, {'status': 'closed'}).status_code == 403
    assert send(person(*with_needs(P.JOBS_DELETE)), 'patch', path, {'status': 'closed'}).status_code == 200
    assert send(editor, 'patch', path, {'status': 'draft'}).status_code == 403  # Opening a closed job again.


def test_old_permissions_follow_the_new_ones_and_never_give_more():
    boss = person(*P.expand(['people.manage']), role='super_admin')
    other = person()
    path = f'{PEOPLE}/users/{other.user_id}/permissions/'

    def held():
        return set(boss.get(f'{PEOPLE}/users/{other.user_id}/').json()['permissions'])

    # The screens that are online send an old one, which stands for all its parts.
    assert send(boss, 'patch', path, {'permissions': {'jobs.manage': True}}).status_code == 200
    assert held() == P.expand(['jobs.manage'])
    # With one part gone, the old one goes too: the version before this one must not get it back.
    assert send(boss, 'patch', path, {'permissions': {'jobs.delete': False}}).status_code == 200
    assert held() == {P.JOBS_READ, P.JOBS_CREATE, P.JOBS_UPDATE}
    assert send(boss, 'patch', path, {'permissions': {'jobs.read': False}}).status_code == 400
    assert send(boss, 'patch', path, {'permissions': {'jobs.delete': True}}).status_code == 200
    assert 'jobs.manage' in held()
    call_command('check_permission_split')


def test_the_database_asks_for_the_same_permission_as_the_api():
    asked = ' '.join(f"{row['qual']} {row['with_check']}" for row in fetch_all(
        "SELECT qual, with_check FROM pg_policies WHERE schemaname='public'"))
    asked += ' '.join(row['body'] for row in fetch_all("SELECT prosrc AS body FROM pg_proc WHERE proname LIKE 'app\\_%%'"))
    assert not [key for key in P.OLD if f"'{key}'" in asked]


@pytest.mark.parametrize('role', ['employee', 'hr', 'admin', 'super_admin', 'created'])
def test_everybody_has_their_own_leave_and_profile_whatever_the_role(role):
    """It comes with the account and not with a permission, so nobody can forget to tick it. The role page shows it as ticked."""
    from datetime import timedelta
    from apps.people.services.common import today
    someone = person(role='employee' if role == 'created' else role)
    if role == 'created':
        made = fetch_one("INSERT INTO roles (name,created_by) VALUES ('Nothing ticked',%s) RETURNING id", (someone.user_id,))['id']
        execute('UPDATE users SET custom_role_id=%s WHERE id=%s', (made, someone.user_id))
    if role != 'super_admin':
        person(*with_needs(P.LEAVE_APPROVE), role='super_admin')  # Somebody who can decide it.
    day = today() + timedelta(days=7)
    day += timedelta(days=(7 - day.weekday()) % 7)  # A Monday.
    asked = send(someone, 'post', HRMS + '/leave/requests', {'from_day': str(day), 'to_day': str(day), 'reason': 'Trip', 'accept_unpaid': 1})
    assert asked.status_code == 201, asked.content
    assert someone.get(f"{HRMS}/leave/requests/{asked.json()['id']}").status_code == 200
    assert send(someone, 'post', f"{HRMS}/leave/requests/{asked.json()['id']}/cancel").status_code == 200
    for path in ('/leave/balance', '/leave/types', '/leave/settings', '/holidays'):
        assert someone.get(HRMS + path).status_code == 200, path
    assert send(someone, 'patch', PEOPLE + '/employees/me/', {'phone': '+91 00000 00001'}).status_code == 200

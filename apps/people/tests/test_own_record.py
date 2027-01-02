"""The colleague list every page needs, and what people may change about themselves."""
import json
from datetime import timedelta

import pytest

from apps.common.db.queries import execute, fetch_one
from apps.hrms.services.leave_rules import today_ist
from apps.hrms.tests.test_protections import browser, people  # noqa: F401

pytestmark = pytest.mark.django_db
BASE = '/api/v1/people/'
OWN = BASE + 'employees/me/'


def patch(user, **values):
    return browser(user).patch(OWN, data=json.dumps(values, default=str), content_type='application/json')


def test_every_employee_can_read_colleagues_but_no_private_fields(people):  # noqa: F811
    execute("UPDATE users SET role='admin' WHERE id=%s", (people['new_manager'].id,))
    execute('UPDATE employees SET left_on=%s WHERE id=%s', (today_ist() - timedelta(days=1), people['ids']['other']))
    rows = browser(people['employee']).get(BASE + 'colleagues/').json()
    assert {row['name']: row['group'] for row in rows} == {
        'employee': 'employee', 'hr': 'hr', 'manager': 'manager', 'new_manager': 'admin'}
    assert set(rows[0]) == {'id', 'user_id', 'name', 'job_title', 'team_id', 'team_name', 'department_name', 'manager_id',
                            'group', 'leads_team'}
    assert not any(row['leads_team'] for row in rows)
    department = fetch_one("INSERT INTO departments (name) VALUES ('Leads') RETURNING id")['id']
    execute("INSERT INTO teams (name,department_id,manager_id) VALUES ('Leads',%s,%s)", (department, people['ids']['hr']))
    rows = browser(people['employee']).get(BASE + 'colleagues/').json()
    assert [row['name'] for row in rows if row['leads_team']] == ['hr']


def test_people_change_their_own_personal_details(people):  # noqa: F811
    values = {'phone': '+91 90000 00001', 'personal_email': 'me@example.com', 'date_of_birth': '1995-04-03', 'address': 'Home',
              'emergency_contact_name': 'Friend', 'emergency_contact_phone': '+91 90000 00002', 'blood_group': 'O-',
              'wedding_date': '2016-02-29'}
    saved = patch(people['employee'], **values)
    assert saved.status_code == 200, saved.content
    assert {key: saved.json()[key] for key in values} == values
    row = fetch_one('SELECT wedding_date,wedding_date_enc FROM employees WHERE id=%s', (people['ids']['employee'],))
    assert row['wedding_date'] is None and '2016' not in row['wedding_date_enc']
    row = fetch_one('SELECT blood_group,blood_group_enc FROM employees WHERE id=%s', (people['ids']['employee'],))
    assert row['blood_group'] is None and 'O-' not in row['blood_group_enc']
    assert patch(people['employee'], blood_group=None).json()['blood_group'] is None
    events = fetch_one("SELECT string_agg(old_value::text || new_value::text, '') AS v FROM audit_events WHERE entity='employees'")['v']
    assert 'blood_group' in events and not any(secret in events for secret in ('O-', 'me@example.com', '1995', '2016', 'Home'))


def test_empty_change_is_not_recorded(people):  # noqa: F811
    assert patch(people['employee']).status_code == 200
    assert fetch_one("SELECT count(*) AS n FROM audit_events WHERE entity='employees'")['n'] == 0


@pytest.mark.parametrize('values,status', [
    ({'job_title': 'CEO'}, 422), ({'manager_id': None}, 422), ({'joined_on': '2020-01-01'}, 422),
    ({'blood_group': 'X'}, 422), ({'personal_email': 'not an address'}, 400), ({'date_of_birth': '2999-01-01'}, 400),
    ({'wedding_date': '2999-01-01'}, 400), ({'date_of_birth': '1995-04-03', 'wedding_date': '1995-04-03'}, 400),
])
def test_work_details_and_bad_values_are_refused(people, values, status):  # noqa: F811
    assert patch(people['employee'], **values).status_code == status

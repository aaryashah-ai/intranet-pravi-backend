"""Who sees whose leave, under company and team rules, and each team's own leave numbers."""
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.hrms.services import accrual, approvals, calendar, escalation, ledger
from apps.hrms.services.leave_rules import today_ist
from .test_phase3_db import _make_employee, _make_user
from .test_protections import API, browser

pytestmark = pytest.mark.django_db
HIDDEN = {'reason', 'decision_note', 'date_of_birth', 'phone', 'personal_email'}


def make_team(name, parent=None):
    department = fetch_one("SELECT id FROM departments WHERE name='Visibility'") or fetch_one(
        "INSERT INTO departments (name) VALUES ('Visibility') RETURNING id")
    return fetch_one('INSERT INTO teams (name,department_id,parent_team_id) VALUES (%s,%s,%s) RETURNING id',
                     (name, department['id'], parent))['id']


@pytest.fixture
def org(settings):
    """head manages parent; lead manages team (below parent); boss is ana's direct manager from outside."""
    settings.GOOGLE_ALLOWED_DOMAINS = ('example.test',)
    names = ('hr', 'head', 'lead', 'boss', 'ana', 'ben', 'child', 'outsider', 'alone')
    users = {name: _make_user(email=f'{name}@example.test', name=name, role='hr' if name == 'hr' else 'employee',
                              grant_leave_manage=name == 'hr') for name in names}
    for user in users.values():
        execute('INSERT INTO google_identities (user_id,subject,hosted_domain) VALUES (%s,%s,%s)',
                (user.id, str(user.id), 'example.test'))
    ids = {name: _make_employee(user.id) for name, user in users.items()}
    parent = make_team('Parent')
    teams = {'parent': parent, 'team': make_team('Team', parent), 'other': make_team('Other')}
    teams['below'] = make_team('Below', teams['team'])
    for name, team in {'head': 'parent', 'lead': 'team', 'ana': 'team', 'ben': 'team', 'child': 'below',
                       'outsider': 'other'}.items():
        execute('UPDATE employees SET team_id=%s WHERE id=%s', (teams[team], ids[name]))
    execute('UPDATE teams SET manager_id=%s WHERE id=%s', (ids['head'], teams['parent']))
    execute('UPDATE teams SET manager_id=%s WHERE id=%s', (ids['lead'], teams['team']))
    execute('UPDATE employees SET manager_id=%s WHERE id=%s', (ids['boss'], ids['ana']))
    # Most tests need teammates to see something. The default is tested on its own.
    execute("UPDATE settings SET member_leave_view='dates'")
    return {'users': users, 'ids': ids, 'teams': teams, 'today': today_ist()}


def rule(org, team=None, **values):
    for name, value in values.items():
        if team is None:
            execute(f'UPDATE settings SET {name}=%s', (value,))
        else:
            execute(f"""INSERT INTO team_settings (team_id,{name},updated_by) VALUES (%s,%s,%s)
                ON CONFLICT (team_id) DO UPDATE SET {name}=excluded.{name}""",
                    (org['teams'][team], value, org['users']['hr'].id))


def leave(org, person='ana', start=0, end=0, status='approved'):
    first, last = (org['today'] + timedelta(days=n) for n in (start, end))
    decided = (org['users']['hr'].id, datetime.now(UTC)) if status == 'approved' else (None, None)
    return fetch_one("""INSERT INTO leave_requests (employee_id,from_day,to_day,days,reason,status,approver_id,
        decided_by,decided_at) VALUES (%s,%s,%s,1,'Private medical reason',%s,%s,%s,%s) RETURNING id""",
        (org['ids'][person], first, last, status, org['ids']['hr'], *decided))['id']


def birthday(org, person, start):
    day = org['today'] + timedelta(days=start)
    execute("""INSERT INTO leave_requests (employee_id,leave_type,from_day,to_day,days,reason,status,approver_id,
        decided_by,decided_at) VALUES (%s,'birthday',%s,%s,1,'Birthday leave','approved',%s,%s,now())""",
            (org['ids'][person], day, day, org['ids']['hr'], org['users']['hr'].id))


def seen(org, viewer, start=-30, end=60, **options):
    first, last = (org['today'] + timedelta(days=n) for n in (start, end))
    return calendar.get_calendar_feed(org['users'][viewer], from_day=first, to_day=last, **options)['leaves']


def viewers(org):
    return {name for name in org['users'] if seen(org, name)}


@pytest.mark.parametrize('scope,managers', [
    ('reports', {'boss'}), ('team', {'boss', 'lead'}), ('team_and_below', {'boss', 'lead', 'head'}),
])
@pytest.mark.parametrize('team', [None, 'team'])
def test_manager_rule_decides_which_managers_see_a_person(org, scope, managers, team):
    leave(org)
    rule(org, member_leave_view='none')
    rule(org, team, manager_leave_scope=scope)
    assert viewers(org) == {'ana', 'hr'} | managers


@pytest.mark.parametrize('view', ['none', 'today', 'dates', 'details'])
@pytest.mark.parametrize('team', [None, 'team'])
def test_teammates_see_exactly_what_the_rule_allows(org, view, team):
    current = leave(org, start=-2, end=3)
    later = leave(org, start=5, end=5)
    pending = leave(org, start=10, end=11, status='pending')
    leave(org, start=-20, end=-15)
    if team:
        rule(org, member_leave_view='details' if view == 'none' else 'none')
    rule(org, team, member_leave_view=view)
    rows = seen(org, 'ben')
    assert {row['id'] for row in rows} == {
        'none': set(), 'today': {current}, 'dates': {current, later}, 'details': {current, later, pending}}[view]
    for row in rows:
        assert row['access'] == 'teammate' and not HIDDEN & set(row)
        assert (row['leave_type'] is None) == (view != 'details')
        assert (row['days'] is None) == (view == 'today')
        if view == 'today':
            assert row['from_day'] == row['to_day'] == org['today']
    assert len(seen(org, 'ana')) == len(seen(org, 'boss')) == len(seen(org, 'hr')) == 4
    for stranger in ('child', 'outsider', 'alone', 'head'):
        assert seen(org, stranger) == []


def test_by_default_only_managers_and_hr_see_leave_and_birthdays(org):
    execute('UPDATE settings SET member_leave_view=DEFAULT')
    leave(org)
    leave(org, 'lead', start=1, end=1)
    birthday(org, 'ana', 3)
    birthday(org, 'lead', 4)
    assert viewers(org) == {'ana', 'lead', 'boss', 'hr'}

    def feed(viewer):
        url = f"{API}leave/calendar?from_day={org['today']}&to_day={org['today'] + timedelta(days=60)}"
        body = browser(org['users'][viewer]).get(url).json()
        return ({row['employee_name'] for row in body['people']}, {row['employee_name'] for row in body['leaves']},
                {row['employee_name'] for row in body['birthdays']})
    assert feed('ben') == ({'ben'}, set(), set())
    assert feed('ana') == ({'ana'}, {'ana'}, {'ana'})
    assert feed('lead') == ({'lead', 'ana', 'ben'}, {'lead', 'ana'}, {'lead', 'ana'})
    assert feed('boss') == ({'boss', 'ana'}, {'ana'}, {'ana'})
    for stranger in ('child', 'outsider', 'alone', 'head'):
        assert feed(stranger) == ({stranger}, set(), set())
    assert feed('hr') == (set(org['ids']), {'ana', 'lead'}, {'ana', 'lead'})


@pytest.mark.parametrize('view', ['none', 'today', 'dates', 'details'])
def test_no_rule_shows_birthdays_to_teammates(org, view):
    birthday(org, 'ana', 0)
    rule(org, member_leave_view=view)
    rule(org, 'team', member_leave_view=view)

    def birthdays(viewer):
        return calendar.get_calendar_feed(org['users'][viewer], from_day=org['today'], to_day=org['today'])['birthdays']
    assert birthdays('ben') == [] and len(birthdays('lead')) == len(birthdays('ana')) == 1
    assert [row['away'] for row in calendar.get_team_today(org['users']['ben'])['people']
            if row['employee_name'] == 'ana'] == ([] if view == 'none' else [False])


def test_today_rule_cannot_be_used_to_find_the_dates(org):
    leave(org, start=-1, end=10)
    rule(org, member_leave_view='today')
    assert seen(org, 'ben', start=1, end=5) == seen(org, 'ben', start=-5, end=-1) == []
    assert len(seen(org, 'ben', start=0, end=0)) == 1


def test_the_rule_of_the_person_shown_applies_not_the_viewers(org):
    leave(org, 'ana')
    leave(org, 'child')
    rule(org, 'below', manager_leave_scope='team_and_below')
    assert {row['employee_name'] for row in seen(org, 'head')} == {'child'}
    assert {row['employee_name'] for row in seen(org, 'lead')} == {'ana', 'child'}


def test_changes_of_team_manager_and_employment_apply_at_once(org):
    leave(org)
    assert viewers(org) == {'ana', 'ben', 'lead', 'boss', 'hr'}
    execute('UPDATE employees SET team_id=%s, manager_id=%s WHERE id=%s',
            (org['teams']['other'], org['ids']['alone'], org['ids']['ana']))
    assert viewers(org) == {'ana', 'outsider', 'alone', 'hr'}
    execute('UPDATE employees SET team_id=NULL WHERE id=%s', (org['ids']['ana'],))
    assert viewers(org) == {'ana', 'alone', 'hr'}
    execute('UPDATE employees SET team_id=%s, left_on=%s WHERE id=%s',
            (org['teams']['other'], org['today'] - timedelta(days=1), org['ids']['ana']))
    assert 'outsider' not in viewers(org) and 'hr' in viewers(org)


def test_team_loop_does_not_hang(org):
    execute('UPDATE teams SET parent_team_id=%s WHERE id=%s', (org['teams']['below'], org['teams']['parent']))
    rule(org, manager_leave_scope='team_and_below')
    leave(org)
    assert 'head' in viewers(org)


def test_calendar_api_hides_reasons_and_values(org):
    leave(org)
    url = f"{API}leave/calendar?from_day={org['today']}&to_day={org['today']}"
    response = browser(org['users']['ben']).get(url)
    row, = response.json()['leaves']
    assert (row['leave_type'], row['access'], row['from_day']) == (None, 'teammate', str(org['today']))
    assert 'Private' not in response.content.decode() and not HIDDEN & set(row)
    rule(org, member_leave_view='today')
    row, = browser(org['users']['ben']).get(url).json()['leaves']
    assert (row['from_day'], row['to_day'], row['days']) == (str(org['today']), str(org['today']), None)
    assert browser(org['users']['hr']).get(url + f"&team_id={org['teams']['other']}").json()['leaves'] == []


def test_teammate_cannot_open_or_decide_the_request(org):
    request_id = leave(org, status='pending')
    rule(org, member_leave_view='details')
    client = browser(org['users']['ben'])
    assert client.get(f'{API}leave/requests/{request_id}').status_code == 403
    assert client.post(f'{API}leave/approvals/{request_id}/approve', data='{}',
                       content_type='application/json').status_code == 403


def test_team_today_lists_the_team_and_who_is_away(org):
    leave(org, start=-1, end=1)
    leave(org, start=2, end=2)
    leave(org, 'lead', status='pending')

    def today(viewer, query=''):
        response = browser(org['users'][viewer]).get(f'{API}leave/team-today{query}')
        assert response.status_code == 200, response.content
        return {row['employee_name']: row for row in response.json()['people']}
    people = today('ben')
    assert {name: row['away'] for name, row in people.items()} == {'ana': True, 'ben': False, 'lead': False}
    assert people['ana']['returns_on'] > str(org['today'] + timedelta(days=2)) and people['ana']['leave_type'] is None
    assert today('lead')['ana']['leave_type'] == 'leave'
    rule(org, member_leave_view='today')
    assert (today('ben')['ana']['away'], today('ben')['ana']['returns_on']) == (True, None)
    rule(org, member_leave_view='none')
    assert set(today('ben')) == {'ben'}  # Hidden people are left out, not shown as present.
    assert set(today('boss')) == {'boss', 'ana'}
    assert set(today('hr')) == {'hr'}
    assert set(today('hr', f"?team_id={org['teams']['team']}")) == {'ana', 'ben', 'lead'}
    assert today('outsider', f"?team_id={org['teams']['team']}") == {}


def test_user_without_an_employee_profile_sees_nothing(org):
    leave(org)
    guest = _make_user(email='guest@example.test', name='guest', role='employee')
    org['users']['guest'] = guest
    assert seen(org, 'guest') == [] and calendar.get_team_today(guest)['people'] == []


# Leave numbers

def credited(org, name):
    return ledger.get_balance_summary(org['users'][name])['total_credited']


def test_each_team_gets_its_own_quarterly_credit_once(org):
    rule(org, leave_days=0)
    rule(org, 'team', leave_days=9)
    execute("UPDATE employees SET joined_on='2020-01-01'")
    period = f"{org['today'].year}-Q1"
    assert accrual.run_leave_credit(org['users']['hr'], period=period).created_entries == 3
    assert accrual.run_leave_credit(org['users']['hr'], period=period).created_entries == 0
    assert [credited(org, name) for name in ('ana', 'ben', 'outsider')] == [Decimal(9), Decimal(9), Decimal(0)]
    summary = ledger.get_balance_summary(org['users']['ana'])
    assert (summary['credit_days'], summary['annual_entitlement']) == (Decimal(9), Decimal(36))


def test_each_team_keeps_its_own_carry_limit(org):
    year = org['today'].year - 1
    execute("UPDATE employees SET joined_on='2020-01-01'")
    for name in ('ana', 'outsider'):
        execute("""INSERT INTO leave_entries (employee_id,days,kind,note,created_by,created_at)
            VALUES (%s,20,'correction','Opening',%s,%s)""",
                (org['ids'][name], org['users']['hr'].id, datetime(year, 6, 1, tzinfo=UTC)))
    execute('UPDATE settings SET leave_carry_limit=14')
    rule(org, 'team', leave_carry_limit=0)
    accrual.run_year_end_expiry(org['users']['hr'], year=year)
    assert [ledger.get_balance_summary(org['users'][name])['available_balance'] for name in ('ana', 'outsider')] == [0, 14]


def test_each_team_escalates_after_its_own_number_of_days(org):
    quick, slow = leave(org, 'ana', 30, 30, 'pending'), leave(org, 'outsider', 30, 30, 'pending')
    rule(org, escalate_after_days=30)
    rule(org, 'team', escalate_after_days=1)
    execute("UPDATE leave_requests SET requested_at=now()-interval '7 days'")
    assert escalation.run_escalation_sweep(actor=org['users']['hr']).escalated_request_ids == (quick,)
    assert fetch_all('SELECT id FROM leave_requests WHERE escalated_at IS NULL') == [{'id': slow}]

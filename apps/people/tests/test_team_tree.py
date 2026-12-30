"""A super admin on top, the team's manager under them, and then everyone else."""
import pytest

from apps.common.db.queries import execute, fetch_one
from .test_api import BASE, patch, post

pytestmark = pytest.mark.django_db


@pytest.fixture
def company(admin, staff, employee_record, department):
    """A super admin, a manager who reports to nobody, and a team that the manager leads."""
    actor, client = admin
    top = employee_record(actor.id)
    manager = employee_record(staff(role="employee")[0].id)
    team = post(client, "/teams/", {"name": "Team", "department_id": str(department), "manager_id": str(manager)}).json()["id"]

    def add(**values):
        return employee_record(staff(role=values.pop("role", "employee"))[0].id, **{"team_id": team, **values})
    return {"client": client, "top": top, "manager": manager, "team": team, "add": add}


def tree(company):
    response = company["client"].get(BASE + f"/teams/{company['team']}/tree/")
    assert response.status_code == 200, response.content
    return {person["id"]: person for person in response.json()["people"]}


def under(company, person_id):
    return tree(company)[str(person_id)]["under_id"]


def test_super_admin_then_manager_then_everyone_else(company):
    lone, senior = company["add"](), company["add"](manager_id=company["manager"])
    junior = company["add"](manager_id=senior)
    people = tree(company)
    assert people[str(company["top"])]["under_id"] is None
    assert people[str(company["top"])]["level"] == "super_admin"
    assert people[str(company["manager"])]["under_id"] == str(company["top"])
    assert people[str(company["manager"])]["level"] == "manager"
    assert people[str(lone)]["under_id"] == str(company["manager"])
    assert people[str(senior)]["under_id"] == str(company["manager"])
    assert people[str(junior)]["under_id"] == str(senior)


def test_someone_who_reports_past_the_manager_still_stands_under_the_manager(company, staff, employee_record):
    outside = employee_record(staff(role="employee")[0].id)
    to_top, to_outside = company["add"](manager_id=company["top"]), company["add"](manager_id=outside)
    people = tree(company)
    assert people[str(to_top)]["under_id"] == people[str(to_outside)]["under_id"] == str(company["manager"])
    assert people[str(to_outside)]["reports_to"] and str(outside) not in people


def test_people_of_the_team_whom_the_manager_reports_to_stand_above_the_manager(company):
    boss = company["add"](manager_id=company["top"])
    execute("UPDATE employees SET manager_id = %s WHERE id = %s", (boss, company["manager"]))
    helper = company["add"](manager_id=boss)
    people = tree(company)
    assert people[str(boss)]["under_id"] == str(company["top"])
    assert people[str(company["manager"])]["under_id"] == str(boss)
    assert people[str(company["manager"])]["reports_to"] is None  # The line already says it.
    assert people[str(helper)]["under_id"] == str(company["manager"]) and people[str(helper)]["reports_to"]
    director = company["add"](manager_id=company["top"])
    execute("UPDATE employees SET manager_id = %s WHERE id = %s", (director, boss))
    people = tree(company)
    assert [people[str(i)]["under_id"] for i in (company["manager"], boss, director)] == [str(boss), str(director), str(company["top"])]


def test_a_manager_whose_own_manager_is_not_in_the_team_stands_under_the_super_admin(company, staff, employee_record):
    outside = employee_record(staff(role="employee")[0].id, manager_id=company["top"])
    execute("UPDATE employees SET manager_id = %s WHERE id = %s", (outside, company["manager"]))
    people = tree(company)
    assert people[str(company["manager"])]["under_id"] == str(company["top"])
    assert people[str(company["manager"])]["reports_to"] and str(outside) not in people


def test_a_loop_above_the_manager_loses_nobody(company):
    boss = company["add"]()
    director = company["add"](manager_id=boss)
    execute("UPDATE employees SET manager_id = %s WHERE id = %s", (director, boss))
    execute("UPDATE employees SET manager_id = %s WHERE id = %s", (boss, company["manager"]))
    people = tree(company)
    for person_id in map(str, (company["manager"], boss, director)):
        for _ in people:
            person_id = people[person_id]["under_id"] or person_id
        assert person_id == str(company["top"])


def test_the_super_admin_the_manager_reports_to_is_on_top_and_others_stand_beside_the_manager(company, staff, employee_record):
    second = employee_record(staff()[0].id)
    execute("UPDATE employees SET manager_id = %s WHERE id = %s", (second, company["manager"]))
    execute("UPDATE employees SET team_id = %s WHERE id = %s", (company["team"], company["top"]))
    people = tree(company)
    assert people[str(second)]["under_id"] is None
    assert people[str(company["top"])]["under_id"] == str(second)


def test_a_super_admin_without_an_employee_record_is_still_on_top(admin, staff, employee_record, department):
    actor, client = admin
    manager = employee_record(staff(role="employee")[0].id)
    team = post(client, "/teams/", {"name": "Team", "department_id": str(department), "manager_id": str(manager)}).json()["id"]
    people = {p["id"]: p for p in client.get(BASE + f"/teams/{team}/tree/").json()["people"]}
    assert people[str(actor.id)]["level"] == "super_admin"
    assert people[str(manager)]["under_id"] == str(actor.id)


def test_a_loop_in_old_data_loses_nobody(company):
    first = company["add"]()
    second = company["add"](manager_id=first)
    execute("UPDATE employees SET manager_id = %s WHERE id = %s", (second, first))
    people = tree(company)
    assert {str(first), str(second)} <= set(people)
    assert str(company["manager"]) in {people[str(first)]["under_id"], people[str(second)]["under_id"]}


def test_an_old_team_without_a_manager_puts_everyone_under_the_super_admin(company):
    member = company["add"]()
    execute("UPDATE teams SET manager_id = NULL WHERE id = %s", (company["team"],))
    assert under(company, member) == str(company["top"])
    assert company["client"].get(BASE + f"/teams/{company['team']}/tree/").json()["has_manager"] is False


def test_every_team_has_a_manager_who_is_not_a_super_admin(company, department):
    client, path = company["client"], f"/teams/{company['team']}/"
    assert post(client, "/teams/", {"name": "New", "department_id": str(department)}).status_code == 400
    assert patch(client, path, {"manager_id": None}).status_code == 400
    assert patch(client, path, {"manager_id": str(company["top"])}).status_code == 400
    assert patch(client, path, {"name": "Renamed"}).status_code == 200


def test_joining_a_team_without_naming_a_manager_means_the_teams_manager(company, staff):
    client = company["client"]
    user, _ = staff(role="employee")
    values = {"user_id": str(user.id), "job_title": "Engineer", "joined_on": "2020-01-01", "team_id": company["team"]}
    person = post(client, "/employees/", values).json()
    assert person["manager_id"] == str(company["manager"])
    # Taking the manager away gives the team's manager back, and the team's manager gets a super admin.
    assert patch(client, f"/employees/{person['id']}/", {"manager_id": None}).json()["manager_id"] == str(company["manager"])
    changed = patch(client, f"/employees/{company['manager']}/", {"team_id": company["team"]})
    assert changed.json()["manager_id"] == str(company["top"])


def test_the_tree_needs_departments_manage(company, staff):
    _, client = staff(role="employee")
    assert client.get(BASE + f"/teams/{company['team']}/tree/").status_code == 403
    assert fetch_one("SELECT COUNT(*) AS n FROM teams")["n"] == 1


# What a member sees of their own team

def seen(client):
    response = client.get(BASE + "/my-teams/")
    assert response.status_code == 200, response.content
    return [{person["id"]: person for person in team["people"]} for team in response.json()]


@pytest.fixture
def member(company, staff, employee_record):
    """Add someone to the team and return their record and browser."""
    def add(**values):
        user, client = staff(role="employee")
        return employee_record(user.id, **{"team_id": company["team"], "manager_id": company["manager"], **values}), client
    return add


def test_a_member_sees_their_team_up_to_the_person_above_them(company, member):
    senior, senior_client = member()
    junior, junior_client = member(manager_id=senior)
    other, other_client = member()
    people, = seen(other_client)
    assert set(people) == {str(i) for i in (company["manager"], senior, junior, other)}
    assert people[str(company["manager"])]["under_id"] is None and people[str(junior)]["under_id"] == str(senior)
    # One step lower, the manager is already too high.
    assert set(seen(junior_client)[0]) == {str(senior), str(junior)}
    assert set(seen(senior_client)[0]) == set(people)


def test_nobody_higher_up_is_named(company, member):
    boss, boss_client = member(manager_id=company["top"])
    execute("UPDATE employees SET manager_id = %s WHERE id = %s", (boss, company["manager"]))
    helper, helper_client = member(manager_id=boss)
    _, client = member()
    people, = seen(client)
    assert not {str(boss), str(company["top"])} & set(people)
    assert {person["reports_to"] for person in people.values()} == {None}
    assert seen(helper_client)[0][str(helper)]["reports_to"]  # their own manager
    assert str(company["top"]) in seen(boss_client)[0]


def test_a_manager_sees_their_own_manager_on_top_when_both_are_in_the_team(company, member):
    boss, _ = member(manager_id=company["top"])
    leader, client = member(manager_id=boss)
    execute("UPDATE teams SET manager_id = %s WHERE id = %s", (leader, company["team"]))
    people, = seen(client)
    assert people[str(boss)]["under_id"] is None and people[str(leader)]["under_id"] == str(boss)
    assert str(company["top"]) not in people


def test_a_manager_sees_every_team_they_run_and_others_see_none(company, staff, employee_record, department):
    user, client = staff(role="employee")
    leader = employee_record(user.id, team_id=company["team"], manager_id=company["manager"])
    assert len(seen(client)) == 1
    post(company["client"], "/teams/", {"name": "Second", "department_id": str(department), "manager_id": str(leader)})
    own, led = seen(client)
    assert str(company["top"]) not in own and led[str(leader)]["under_id"] == str(company["top"])
    execute("UPDATE teams SET is_active = false WHERE name = 'Second'")
    assert len(seen(client)) == 1
    user, client = staff(role="employee")
    assert seen(client) == []
    employee_record(user.id)
    assert seen(client) == []

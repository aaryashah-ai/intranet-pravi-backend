"""Who is under whom in a team. A super admin is always on top, then the team's manager, then everyone else."""
from apps.common import permissions as P
from apps.common.authorization import require_permission
from apps.people.queries import employees, organization
from .common import found, today


def top_super_admin(manager_id=None):
    """The super admin above this manager, or else the one who has been here longest."""
    if manager_id is not None:
        for person in employees.reporting_chain_people(manager_id):
            if person["role"] == "super_admin" and person["is_current"]:
                return person
    return employees.first_super_admin(today())


def build(team_id, manager_id):
    """The people of a team, each with the person they stand under. Reporting lines decide, within this shape:

    super admin > the team's manager > everyone else. Someone in the team whom the manager reports to stands between the
    super admin and the manager. Anyone else whose own manager is not below the team's manager stands directly under the team's manager.
    """
    people = {person["id"]: person for person in employees.team_people(team_id, manager_id, today())}
    manager = people.get(manager_id)
    top = top_super_admin(manager_id if manager else None)
    if top is not None:
        people.setdefault(top["id"], top)
    top_id = top and top["id"]

    above = set()  # People of this team whom the manager reports to. They cannot stand under the manager.
    step = manager
    while step is not None and step["manager_id"] in people and step["manager_id"] not in (top_id, manager_id, *above):
        above.add(step["manager_id"])
        step = people[step["manager_id"]]

    default = manager_id if manager else top_id
    under = {}
    for person_id, person in people.items():
        own = person["manager_id"]
        if person_id == top_id:
            continue
        if person["role"] == "super_admin":
            under[person_id] = top_id
        elif person_id == manager_id or person_id in above:
            under[person_id] = own if own in above and own != person_id else top_id
        else:
            under[person_id] = own if own in people and own not in (top_id, person_id, *above) else default

    def reaches_the_top(person_id):
        seen = set()
        while person_id in under and person_id not in seen:
            seen.add(person_id)
            person_id = under[person_id]
        return person_id not in seen
    for person_id in list(under):
        if not reaches_the_top(person_id):
            under[person_id] = top_id if person_id == manager_id or person_id in above else default  # Old data can hold a loop. Nobody goes missing.

    return [{
        "id": person_id, "user_id": person["user_id"], "name": person["name"], "job_title": person["job_title"],
        "under_id": under.get(person_id), "in_team": person["team_id"] == team_id,
        "level": "super_admin" if person_id == top_id or person["role"] == "super_admin"
        else "manager" if person_id == manager_id else "member",
        # Named only where it differs from the tree. This person approves their leave.
        "reports_to": person["manager_name"] if person["manager_id"] not in (None, under.get(person_id)) else None,
    } for person_id, person in people.items()]


def team_tree(actor, team_id):
    require_permission(actor, P.DEPARTMENTS_READ)
    team = found(organization.get_team(team_id), "Team")
    return {"team_id": team_id, "has_manager": employees.active_employee(team["manager_id"], today()) is not None,
            "people": build(team_id, team["manager_id"])}


def seen_by(person_id, people):
    """The part of a tree that a member may see: from the person directly above them down, and nobody higher up."""
    own = next((person for person in people if person["id"] == person_id), None)
    if own is None:
        return []
    root = own["under_id"] or person_id
    seen, found_new = {root}, True
    while found_new:
        below = {person["id"] for person in people if person["under_id"] in seen} - seen
        seen |= below
        found_new = bool(below)
    # Whom others report to can be someone higher up. Everybody knows their own manager.
    return [{**person, "under_id": None if person["id"] == root else person["under_id"],
             "reports_to": person["reports_to"] if person["id"] == person_id else None}
            for person in people if person["id"] in seen]


def own_teams(actor):
    """For everyone in a team. The whole tree needs departments.manage."""
    trees = [{"team_id": team["id"], "team_name": team["name"],
              "people": seen_by(team["employee_id"], build(team["id"], team["manager_id"]))}
             for team in organization.teams_of(actor.id)]
    return [tree for tree in trees if tree["people"]]

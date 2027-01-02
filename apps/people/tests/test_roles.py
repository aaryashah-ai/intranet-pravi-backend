"""Roles that a super admin creates."""
from uuid import uuid4

import pytest

from apps.common import permissions as P
from apps.common.db.queries import execute, fetch_all, fetch_one
from .test_api import BASE, patch, post

pytestmark = pytest.mark.django_db
VIEWER = {"name": "Leave viewer", "description": "Reads leave", "permissions": ["leave.requests"]}


def held(client, user_id):
    return set(client.get(BASE + f"/users/{user_id}/").json()["permissions"])


def person(client, role_id, email="new@example.test", **extra):
    return post(client, "/users/", {"email": email, "name": "New", "role": "employee", "custom_role_id": role_id, **extra})


def test_a_new_user_gets_what_the_created_role_gives(admin):
    _, client = admin
    role = post(client, "/roles/", VIEWER)
    assert role.status_code == 201 and role.json()["people"] == 0
    user = person(client, role.json()["id"], permissions={"jobs.manage": True})
    assert user.status_code == 201, user.content
    assert user.json()["role"] == "employee" and user.json()["custom_role_name"] == "Leave viewer"
    assert set(user.json()["permissions"]) == P.expand(["leave.requests", "jobs.manage"])
    assert client.get(BASE + "/roles/").json()[0]["people"] == 1
    # What comes with the role cannot be taken from one person.
    path = f"/users/{user.json()['id']}/permissions/"
    assert patch(client, path, {"permissions": {"leave.requests": False}}).status_code == 400


def test_changing_a_role_changes_everyone_with_it_and_keeps_additional_access(admin):
    _, client = admin
    role = post(client, "/roles/", VIEWER).json()["id"]
    user = person(client, role, permissions={"jobs.manage": True}).json()["id"]
    changed = patch(client, f"/roles/{role}/", {"permissions": ["leave.requests", "leave.approve"]})
    assert changed.status_code == 200
    assert held(client, user) == P.expand(["leave.requests", "leave.approve", "jobs.manage"])
    assert patch(client, f"/roles/{role}/", {"permissions": ["holidays.manage"]}).status_code == 200
    assert held(client, user) == P.expand(["holidays.manage", "jobs.manage"])
    actions = [row["action"] for row in fetch_all("SELECT action FROM audit_events WHERE entity = 'roles'")]
    assert sorted(actions) == ["role.created", "role.updated", "role.updated"]


def test_moving_between_created_and_built_in_roles(admin):
    _, client = admin
    role = post(client, "/roles/", VIEWER).json()["id"]
    user = person(client, role).json()["id"]
    hr = patch(client, f"/users/{user}/", {"role": "hr"}).json()
    assert hr["custom_role_id"] is None and "leave.manage" in hr["permissions"]
    back = patch(client, f"/users/{user}/", {"role": "employee", "custom_role_id": role}).json()
    assert back["custom_role_name"] == "Leave viewer" and back["permissions"] == sorted(P.expand(["leave.requests"]))
    assert patch(client, f"/users/{user}/", {"custom_role_id": None}).json()["permissions"] == sorted(P.expand(["ai.use"]))
    assert patch(client, f"/users/{user}/", {"role": "admin", "custom_role_id": role}).status_code == 400
    assert patch(client, f"/users/{user}/", {"custom_role_id": str(uuid4())}).status_code == 404


def test_viewing_and_approving_leave_are_separate_and_approving_needs_viewing(admin, staff):
    _, client = admin
    assert post(client, "/roles/", {**VIEWER, "permissions": ["leave.approve"]}).status_code == 400
    assert post(client, "/roles/", VIEWER).status_code == 201
    user, _ = staff(role="employee", permissions=set())
    path = f"/users/{user.id}/permissions/"
    assert patch(client, path, {"permissions": {"leave.approve": True}}).status_code == 400
    assert patch(client, path, {"permissions": {"leave.approve": True, "leave.requests": True}}).status_code == 200
    assert patch(client, path, {"permissions": {"leave.requests": False}}).status_code == 400
    assert patch(client, path, {"permissions": {"leave.requests": False, "leave.approve": False}}).status_code == 200


def test_changing_a_built_in_role_changes_its_people_and_new_ones(admin, staff):
    _, client = admin
    hr, _ = staff(role="hr")
    assert patch(client, f"/users/{hr.id}/permissions/", {"permissions": {"holidays.manage": True}}).status_code in (200, 400)
    before = held(client, hr.id)
    keep = sorted(before - P.expand(["leave.approve", "leave.manage"]))
    changed = patch(client, "/roles/built-in/hr/", {"permissions": keep})
    assert changed.status_code == 200 and changed.json() == {"role": "hr", "permissions": keep}
    assert held(client, hr.id) == set(keep)
    new = post(client, "/users/", {"email": "h@example.test", "name": "H", "role": "hr"}).json()
    assert set(new["permissions"]) == set(keep) and "calls.log" in keep  # HR may keep logging calls.
    defaults = {row["key"]: row["default_roles"] for row in client.get(BASE + "/permissions/").json()}
    assert "hr" not in defaults["leave.approve"] and "super_admin" in defaults["leave.approve"]
    assert patch(client, "/roles/built-in/hr/", {"permissions": sorted(before)}).status_code == 200
    assert held(client, hr.id) == before
    events = fetch_all("SELECT entity_id FROM audit_events WHERE action = 'role.updated'")
    assert [row["entity_id"] for row in events] == ["hr", "hr"]


def test_the_employee_role_does_not_reach_people_with_a_created_role(admin, staff):
    _, client = admin
    role = post(client, "/roles/", VIEWER).json()["id"]
    viewer = person(client, role).json()["id"]
    plain, _ = staff(role="employee")
    assert patch(client, "/roles/built-in/employee/", {"permissions": ["reviews.do"]}).status_code == 200
    assert held(client, plain.id) == P.expand(["reviews.do"]) and held(client, viewer) == P.expand(["leave.requests"])


def test_limits_of_changing_built_in_roles(admin, staff):
    _, client = admin
    path = "/roles/built-in/{}/"
    assert patch(client, path.format("super_admin"), {"permissions": []}).status_code == 400
    assert patch(client, path.format("admin"), {"permissions": ["calls.log", "pay.view"]}).status_code == 400
    assert patch(client, path.format("hr"), {"permissions": ["leave.approve"]}).status_code == 400
    assert patch(client, path.format("hr"), {"permissions": ["no.such"]}).status_code == 404
    assert patch(client, path.format("boss"), {"permissions": []}).status_code == 422
    for role in ("admin", "hr", "employee"):
        _, other = staff(role=role, permissions={"people.manage"})
        assert patch(other, path.format("employee"), {"permissions": ["people.manage"]}).status_code == 403


def test_names_and_permissions_are_checked(admin):
    _, client = admin
    assert post(client, "/roles/", VIEWER).status_code == 201
    for name, status in (("LEAVE VIEWER", 409), ("Admin", 409), ("  ", 422)):
        assert post(client, "/roles/", {**VIEWER, "name": name}).status_code == status
    assert post(client, "/roles/", {**VIEWER, "name": "A", "permissions": ["no.such"]}).status_code == 404
    assert post(client, "/roles/", {**VIEWER, "name": "B", "permissions": ["calls.log", "pay.view"]}).status_code == 400


def test_a_role_in_use_cannot_be_deleted(admin):
    _, client = admin
    role = post(client, "/roles/", VIEWER).json()["id"]
    user = person(client, role).json()["id"]
    assert client.delete(BASE + f"/roles/{role}/").status_code == 409
    assert patch(client, f"/users/{user}/", {"custom_role_id": None}).status_code == 200
    assert client.delete(BASE + f"/roles/{role}/").status_code == 204
    assert client.get(BASE + "/roles/").json() == []


@pytest.mark.parametrize("actor_role", ["admin", "hr", "employee"])
def test_only_super_admins_change_or_give_created_roles(admin, staff, actor_role):
    _, client = admin
    role = post(client, "/roles/", VIEWER).json()["id"]
    user = person(client, role).json()["id"]
    _, other = staff(role=actor_role, permissions={"people.manage"})
    assert other.get(BASE + "/roles/").status_code == 200
    assert post(other, "/roles/", {**VIEWER, "name": "Mine"}).status_code == 403
    assert patch(other, f"/roles/{role}/", {"permissions": ["leave.manage"]}).status_code == 403
    assert other.delete(BASE + f"/roles/{role}/").status_code == 403
    assert person(other, role, email="two@example.test").status_code == 403
    assert patch(other, f"/users/{user}/", {"custom_role_id": None}).status_code == 403
    assert patch(other, f"/users/{user}/", {"role": "hr"}).status_code == 403
    assert patch(other, f"/users/{user}/", {"name": "Renamed"}).status_code == 200


def test_someone_who_only_manages_people_cannot_make_an_hr_account(staff):
    _, client = staff(role="employee", permissions={"people.manage"})
    values = {"email": "x@example.test", "name": "X", "role": "hr"}
    assert post(client, "/users/", values).status_code == 403
    assert post(client, "/users/", {**values, "role": "employee"}).status_code == 201


def test_the_database_keeps_created_roles_with_the_employee_role(admin, staff):
    from django.db import IntegrityError, transaction
    _, client = admin
    role = post(client, "/roles/", VIEWER).json()["id"]
    user, _ = staff(role="hr")
    with pytest.raises(IntegrityError), transaction.atomic():
        execute("UPDATE users SET custom_role_id = %s WHERE id = %s", (role, user.id))
    assert fetch_one("SELECT custom_role_id FROM users WHERE id = %s", (user.id,))["custom_role_id"] is None

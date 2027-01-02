import json
from uuid import uuid4

import pytest
from django.test import Client

from apps.common import permissions as P
from apps.common.db.queries import execute, fetch_all, fetch_one
from apps.common.tests.test_authentication import login_session

pytestmark = pytest.mark.django_db
BASE = "/api/v1/people"
# What has to be known about somebody who is added with an employee record.
ABOUT = {"date_of_birth": "1995-05-12", "blood_group": "O+", "emergency_contact_name": "Kin", "emergency_contact_relation": "Father",
         "emergency_contact_phone": "98765 43210"}


def post(client, path, values):
    return client.post(BASE + path, values, content_type="application/json")


@pytest.fixture
def lead(staff, employee_record):
    """Every team needs a manager."""
    return str(employee_record(staff(role="employee")[0].id))


def patch(client, path, values):
    return client.patch(BASE + path, values, content_type="application/json")


def test_people_endpoints_require_session_and_protect_against_csrf(admin):
    actor, _ = admin
    assert Client().get(BASE + "/users/").status_code == 401
    client = Client(enforce_csrf_checks=True)
    login_session(client, actor.id)
    assert post(client, "/departments/", {"name": "Engineering"}).status_code == 403
    csrf = client.get("/accounts/csrf/").json()["csrfToken"]
    response = client.post(BASE + "/departments/", {"name": "Engineering"},
                           content_type="application/json", HTTP_X_CSRFTOKEN=csrf)
    assert response.status_code == 201
    assert response["Cache-Control"] == "private, no-store"


def test_create_account_with_profile_and_default_powers(admin, department, lead):
    _, client = admin
    team = post(client, "/teams/", {"name": "Platform", "department_id": str(department), "manager_id": lead}).json()
    response = post(client, "/users/", {
        "email": " NEW.HR@Example.Test ", "name": " New HR ", "role": "hr",
        "permissions": {"reviews.do": True},
        "employee": {"job_title": "Recruiter", "joined_on": "2020-01-01", "team_id": team["id"], **ABOUT},
    })
    assert response.status_code == 201
    user = response.json()
    assert user["email"] == "new.hr@example.test" and user["name"] == "New HR"
    assert {"calls.log", "pay.view", "reviews.do"} <= set(user["permissions"])
    profile = fetch_one("SELECT * FROM employees WHERE user_id = %s", (user["id"],))
    assert profile["team_id"] == uuid_from(team["id"])
    assert profile["application_id"] is None
    assert profile["meeting_provider"] == "google_meet"


def uuid_from(value):
    from uuid import UUID
    return UUID(value)


def test_duplicate_company_email_returns_conflict(admin):
    _, client = admin
    values = {"email": "person@example.test", "name": "Person", "role": "employee"}
    assert post(client, "/users/", values).status_code == 201
    assert post(client, "/users/", {**values, "email": "PERSON@EXAMPLE.TEST"}).status_code == 409


@pytest.mark.parametrize("email,status", [
    ("parv.shah@example.test", 201), ("Parv.Shah2@example.test", 201), ("parv@example.test", 201), ("p-shah@example.test", 201),
    ("parv.shah@exampl.test", 400), (".parv@example.test", 400), ("parv+shah@example.test", 400),
])
def test_a_company_email_is_any_name_at_the_company_domain(admin, email, status):
    _, client = admin
    assert post(client, "/users/", {"email": email, "name": "Parv Shah", "role": "employee"}).status_code == status


def test_adding_somebody_needs_everything_but_the_wedding_date(admin):
    _, client = admin
    values = {"email": "new@example.test", "name": "New", "role": "employee",
              "employee": {"job_title": "Analyst", "joined_on": "2020-01-01", **ABOUT}}
    for field in ABOUT:
        refused = post(client, "/users/", {**values, "employee": {**values["employee"], field: None}})
        assert refused.status_code == 400 and refused.json()["detail"].startswith("Add the "), field
    assert fetch_one("SELECT id FROM users WHERE email = 'new@example.test'") is None
    assert post(client, "/users/", values).status_code == 201


@pytest.mark.parametrize("typed,kept", [("98765 43210", "+91 98765 43210"), ("+91-98765-43210", "+91 98765 43210"),
                                        ("09876543210", "+91 98765 43210"), ("9123456789", "+91 91234 56789"),
                                        ("12345 67890", None), ("98765 4321", None), ("+44 20 7946 0958", None)])
def test_mobile_numbers_are_indian(admin, typed, kept):
    _, client = admin
    created = post(client, "/users/", {"email": "new@example.test", "name": "New", "role": "employee",
                                       "employee": {"job_title": "Analyst", "joined_on": "2020-01-01", **ABOUT}}).json()
    record = fetch_one("SELECT id FROM employees WHERE user_id = %s", (created["id"],))["id"]
    answer = patch(client, f"/employees/{record}/", {"emergency_contact_phone": typed})
    assert answer.status_code == (200 if kept else 400)
    if kept:
        assert answer.json()["emergency_contact_phone"] == kept and answer.json()["emergency_contact_relation"] == "Father"


@pytest.mark.parametrize("email", ["not-email", "user@gmail.com", "user@other.test"])
def test_only_company_accounts_can_be_provisioned(admin, email):
    _, client = admin
    assert post(client, "/users/", {"email": email, "name": "User", "role": "employee"}).status_code == 400


def test_account_creation_requires_configured_domain(admin, settings):
    _, client = admin
    settings.GOOGLE_ALLOWED_DOMAINS = ()
    # Existing login sessions fail closed when their allowed domain is removed.
    assert post(client, "/users/", {"email": "user@example.test", "name": "User", "role": "employee"}).status_code == 401


def test_failed_nested_profile_rolls_back_account_and_audit(admin):
    _, client = admin
    before = fetch_one("SELECT COUNT(*) AS n FROM audit_events")["n"]
    response = post(client, "/users/", {
        "email": "failed@example.test", "name": "Failed", "role": "hr",
        "employee": {"job_title": "Recruiter", "joined_on": "2020-01-01", "manager_id": str(uuid4()), **ABOUT},
    })
    assert response.status_code == 400
    assert fetch_one("SELECT id FROM users WHERE email = 'failed@example.test'") is None
    assert fetch_one("SELECT COUNT(*) AS n FROM audit_events")["n"] == before


def test_admin_default_grants_and_extra_grant_limits(staff):
    _, client = staff(role="admin")
    base = {"email": "hr@example.test", "name": "HR", "role": "hr"}
    response = post(client, "/users/", base)
    assert response.status_code == 201
    assert {"calls.log", "pay.view"} <= set(response.json()["permissions"])
    bad = post(client, "/users/", {**base, "email": "extra@example.test", "permissions": {"reviews.do": True}})
    assert bad.status_code == 403
    assert fetch_one("SELECT id FROM users WHERE email = 'extra@example.test'") is None
    for role in ("admin", "super_admin"):
        assert post(client, "/users/", {**base, "role": role}).status_code == 403


def test_delegated_people_power_works_independently_of_role(staff):
    _, client = staff(role="hr", permissions={"people.manage"})
    assert post(client, "/users/", {"email": "new@example.test", "name": "New", "role": "employee"}).status_code == 201
    assert post(client, "/users/", {"email": "boss@example.test", "name": "Boss", "role": "admin"}).status_code == 403


def test_permission_batch_is_atomic_and_dependency_order_does_not_follow_json_order(admin, staff):
    _, client = admin
    target, _ = staff(role="hr", permissions=set())
    path = f"/users/{target.id}/permissions/"
    response = patch(client, path, {"permissions": {"calls.log": True, "pay.view": True}})
    assert response.status_code == 200 and "calls.log" in response.json()["permissions"]
    response = patch(client, path, {"permissions": {"reviews.do": True, "unknown.power": True}})
    assert response.status_code == 404
    response = patch(client, path, {"permissions": {"interviews.take": True, "pay.view": False}})
    assert response.status_code == 400  # It comes with the HR role.
    assert client.get(BASE + f"/users/{target.id}/").json()["permissions"] == sorted(P.expand(["calls.log", "pay.view"]))


def test_self_privilege_changes_and_admin_changes_to_admins_are_forbidden(admin, staff):
    actor, client = admin
    assert patch(client, f"/users/{actor.id}/permissions/", {"permissions": {"jobs.manage": False}}).status_code == 403
    assert patch(client, f"/users/{actor.id}/", {"role": "employee"}).status_code == 403
    _, other_client = staff(role="admin")
    assert patch(other_client, f"/users/{actor.id}/", {"name": "Changed"}).status_code == 403
    assert post(other_client, f"/users/{actor.id}/deactivate/", {}).status_code == 403


def comes_with(role):
    return {row["key"] for row in fetch_all("SELECT key FROM permissions WHERE default_roles ? %s", (role,))}


def test_changing_the_role_swaps_its_access_and_keeps_additional_access(admin, staff):
    _, client = admin
    created = post(client, "/users/", {"email": "p@example.test", "name": "P", "role": "employee",
                                       "permissions": {"reviews.do": True}}).json()
    assert set(created["permissions"]) == comes_with("employee") | P.expand(["reviews.do"])
    _, hr_client = staff(role="hr")  # HR may change the role, but not the additional access.
    path = f"/users/{created['id']}/"
    promoted = patch(hr_client, path, {"role": "hr"})
    assert promoted.status_code == 200 and set(promoted.json()["permissions"]) == comes_with("hr") | P.expand(["reviews.do"])
    assert patch(hr_client, path, {"permissions": {"interviews.take": True}}).status_code == 403
    moved = patch(client, path, {"role": "admin"}).json()["permissions"]
    assert set(moved) == comes_with("admin") | P.expand(["reviews.do"]) and "calls.log" not in moved
    back = patch(client, path, {"role": "employee", "permissions": {"reviews.do": False}})
    assert back.status_code == 200 and back.json()["permissions"] == sorted(P.expand(["ai.use"]))


def test_saving_the_role_gives_back_its_missing_access_but_other_edits_do_not(admin, staff):
    _, client = admin
    target, _ = staff(role="hr", permissions={"reviews.do"})
    path = f"/users/{target.id}/"
    assert patch(client, path, {"name": "Renamed"}).json()["permissions"] == sorted(P.expand(["reviews.do"]))
    assert set(patch(client, path, {"role": "hr"}).json()["permissions"]) == comes_with("hr") | P.expand(["reviews.do"])


def test_saving_your_own_unchanged_role_does_not_change_your_access(staff):
    actor, client = staff(role="super_admin", permissions={"people.manage"})
    response = patch(client, f"/users/{actor.id}/", {"role": "super_admin", "name": "Me"})
    assert response.status_code == 200 and response.json()["permissions"] == sorted(P.expand(["people.manage"]))


def test_permission_catalog_says_which_roles_have_each_permission(admin):
    _, client = admin
    catalog = {p["key"]: set(p["default_roles"]) for p in client.get(BASE + "/permissions/").json()}
    assert catalog["calls.log"] == {"hr"} and catalog["reviews.do"] == {"super_admin"}
    assert catalog["people.manage"] == {"hr", "admin", "super_admin"}


def test_deactivation_ends_existing_session_and_is_idempotent(admin, staff):
    _, client = admin
    target, target_client = staff(role="employee")
    assert target_client.get("/api/v1/me/").status_code == 200
    for _ in range(2):
        response = post(client, f"/users/{target.id}/deactivate/", {})
        assert response.status_code == 200 and response.json()["is_active"] is False
    assert target_client.get("/api/v1/me/").status_code == 401


def test_people_and_department_powers_are_separate(staff):
    _, people = staff(role="employee", permissions={"people.manage"})
    _, organization = staff(role="employee", permissions={"departments.manage"})
    assert post(people, "/departments/", {"name": "Forbidden"}).status_code == 403
    assert post(organization, "/departments/", {"name": "Allowed"}).status_code == 201
    assert post(organization, "/users/", {"email": "new@example.test", "name": "New", "role": "employee"}).status_code == 403


def test_department_uniqueness_and_bound_sql(admin):
    _, client = admin
    assert post(client, "/departments/", {"name": "Engineering"}).status_code == 201
    assert post(client, "/departments/", {"name": "engineering"}).status_code == 409
    name = "Sales'); DROP TABLE users; --"
    assert post(client, "/departments/", {"name": name}).json()["name"] == name
    assert fetch_one("SELECT COUNT(*) AS n FROM users")["n"] > 0


def test_retired_departments_and_teams_remain_readable_but_not_selectable(admin, department, lead):
    _, client = admin
    team = post(client, "/teams/", {"name": "Team", "department_id": str(department), "manager_id": lead}).json()
    assert patch(client, f"/departments/{department}/", {"is_active": False}).status_code == 200
    assert client.get(BASE + "/departments/?active=true").json()["items"] == []
    assert client.get(BASE + "/teams/?active=true").json()["items"] == []
    assert client.get(BASE + f"/teams/{team['id']}/").status_code == 200
    assert client.get(BASE + "/teams/?active=false").json()["items"][0]["selectable"] is False
    assert post(client, "/teams/", {"name": "New", "department_id": str(department), "manager_id": lead}).status_code == 400
    assert client.delete(BASE + f"/departments/{department}/").status_code == 405


def test_team_cycles_and_department_mismatch_are_rejected(admin, department, lead):
    _, client = admin
    root = post(client, "/teams/", {"name": "Root", "department_id": str(department), "manager_id": lead}).json()
    child = post(client, "/teams/", {"name": "Child", "department_id": str(department), "parent_team_id": root["id"], "manager_id": lead}).json()
    assert patch(client, f"/teams/{root['id']}/", {"parent_team_id": child["id"]}).status_code == 400
    assert patch(client, f"/teams/{root['id']}/", {"parent_team_id": root["id"]}).status_code == 400
    other = post(client, "/departments/", {"name": "Other"}).json()
    assert post(client, "/teams/", {"name": "Mismatch", "department_id": other["id"], "parent_team_id": root["id"]}).status_code == 400


def test_team_move_updates_subtree_and_derived_employee_department(admin, staff, employee_record, department, lead):
    _, client = admin
    root = post(client, "/teams/", {"name": "Root", "department_id": str(department), "manager_id": lead}).json()
    child = post(client, "/teams/", {"name": "Child", "department_id": str(department), "parent_team_id": root["id"], "manager_id": lead}).json()
    user, user_client = staff(role="employee")
    employee_record(user.id, team_id=child["id"])
    target = post(client, "/departments/", {"name": "New department"}).json()
    assert patch(client, f"/teams/{child['id']}/", {"department_id": target["id"]}).status_code == 400
    assert patch(client, f"/teams/{root['id']}/", {"department_id": target["id"]}).status_code == 200
    assert user_client.get(BASE + "/employees/me/").json()["department_id"] == target["id"]
    assert client.get(BASE + f"/teams/{child['id']}/").json()["department_id"] == target["id"]
    events = fetch_all("SELECT new_value FROM audit_events WHERE action = 'teams.updated'")
    assert len(events) == 2
    assert all(json.loads(event["new_value"])["values"]["department_id"] == target["id"] for event in events)


def test_retiring_parent_retires_children_and_reactivation_is_explicit(admin, department, lead):
    _, client = admin
    root = post(client, "/teams/", {"name": "Root", "department_id": str(department), "manager_id": lead}).json()
    child = post(client, "/teams/", {"name": "Child", "department_id": str(department), "parent_team_id": root["id"], "manager_id": lead}).json()
    assert patch(client, f"/teams/{root['id']}/", {"is_active": False}).status_code == 200
    assert client.get(BASE + "/teams/?active=true").json()["total"] == 0
    assert patch(client, f"/teams/{child['id']}/", {"is_active": True}).status_code == 400
    assert patch(client, f"/teams/{root['id']}/", {"is_active": True}).status_code == 200
    assert client.get(BASE + f"/teams/{child['id']}/").json()["is_active"] is False


def test_lead_assignments_require_active_employees(admin, staff, employee_record, department):
    _, client = admin
    user, _ = staff(role="employee")
    employee_id = employee_record(user.id)
    assert patch(client, f"/departments/{department}/", {"head_id": str(employee_id)}).status_code == 200
    execute("UPDATE users SET is_active = FALSE WHERE id = %s", (user.id,))
    assert post(client, "/teams/", {"name": "Team", "department_id": str(department), "manager_id": str(employee_id)}).status_code == 400
    assert post(client, "/departments/", {"name": "Bad head", "head_id": str(uuid4())}).status_code == 400


def test_private_employee_records_are_scoped_and_directory_omits_personal_fields(admin, staff, employee_record):
    _, admin_client = admin
    first, first_client = staff(role="employee")
    other, _ = staff(role="employee")
    own_id = employee_record(first.id)
    other_id = employee_record(other.id)
    assert first_client.get(BASE + "/employees/me/").json()["address"] == "private-address"
    assert first_client.get(BASE + f"/employees/{own_id}/").status_code == 200
    assert first_client.get(BASE + f"/employees/{other_id}/").status_code == 404
    assert first_client.get(BASE + "/employees/").status_code == 403
    assert first_client.get(BASE + "/directory/").status_code == 403
    work = admin_client.get(BASE + "/directory/").json()["items"]
    assert len(work) == 2
    assert all(not ({"phone", "address", "personal_email", "date_of_birth"} & set(row)) for row in work)


def test_employee_creation_update_preferences_and_duplicate_profile(admin, staff, department, lead):
    _, client = admin
    user, user_client = staff(role="employee")
    team = post(client, "/teams/", {"name": "Team", "department_id": str(department), "manager_id": lead}).json()
    values = {"user_id": str(user.id), "job_title": "Engineer", "joined_on": "2020-01-01", "team_id": team["id"]}
    response = post(client, "/employees/", values)
    assert response.status_code == 201
    employee_id = response.json()["id"]
    assert post(client, "/employees/", values).status_code == 409
    assert patch(client, f"/employees/{employee_id}/", {"phone": "+91 90000 00009", "address": "sensitive-address"}).status_code == 200
    assert patch(user_client, "/employees/me/meeting-preference/", {"meeting_provider": "zoom"}).status_code == 200
    assert patch(user_client, "/employees/me/meeting-preference/", {"meeting_provider": "zoom", "manager_id": None}).status_code == 422
    assert patch(user_client, f"/employees/{employee_id}/", {"job_title": "Boss"}).status_code == 403
    audit = " ".join(row["new_value"] for row in fetch_all("SELECT new_value FROM audit_events"))
    assert "90000 00009" not in audit and "sensitive-address" not in audit


def test_employee_reporting_loops_are_rejected(admin, staff, employee_record):
    _, client = admin
    first, _ = staff(role="employee")
    second, _ = staff(role="employee")
    third, _ = staff(role="employee")
    a = employee_record(first.id)
    b = employee_record(second.id, manager_id=a)
    c = employee_record(third.id, manager_id=b)
    for manager_id in (a, c):
        assert patch(client, f"/employees/{a}/", {"manager_id": str(manager_id)}).status_code == 400
    assert fetch_one("SELECT manager_id FROM employees WHERE id = %s", (a,))["manager_id"] is None


def test_direct_reports_use_employee_relationship_without_private_details(staff, employee_record):
    boss, client = staff(role="employee")
    report, _ = staff(role="employee")
    stranger, _ = staff(role="employee")
    boss_id = employee_record(boss.id)
    report_id = employee_record(report.id, manager_id=boss_id)
    employee_record(stranger.id)
    rows = client.get(BASE + "/direct-reports/").json()
    assert [row["id"] for row in rows] == [str(report_id)]
    assert "address" not in rows[0] and "phone" not in rows[0]


def test_assignment_lookup_requires_correct_power_and_current_explicit_grant(staff, employee_record):
    _, client = staff(role="employee", permissions={"reviews.assign"})
    reviewer, _ = staff(role="employee", permissions={"reviews.do"})
    interviewer, _ = staff(role="employee", permissions={"interviews.take"})
    reviewer_id = employee_record(reviewer.id)
    employee_record(interviewer.id)
    assert client.get(BASE + "/directory/").status_code == 403
    assert client.get(BASE + "/directory/?permission=interviews.take").status_code == 403
    response = client.get(BASE + "/directory/?permission=reviews.do").json()
    assert [row["id"] for row in response["items"]] == [str(reviewer_id)]
    execute("DELETE FROM user_permissions WHERE user_id = %s", (reviewer.id,))
    assert client.get(BASE + "/directory/?permission=reviews.do").json()["items"] == []


@pytest.mark.parametrize("path,values,status", [
    ("/departments/", {"name": " "}, 422),
    ("/departments/", {"name": "Name", "created_by": "forged"}, 422),
    ("/users/", {"name": "User", "email": "new@example.test", "role": "employee", "permissions": {"jobs.manage": "false"}}, 422),
    ("/employees/", {"user_id": "invalid", "joined_on": "bad-date"}, 422),
])
def test_malformed_or_unexpected_input_is_rejected(admin, path, values, status):
    _, client = admin
    assert post(client, path, values).status_code == status


def test_pagination_and_empty_page_keep_total(admin):
    _, client = admin
    for name in ("A", "B", "C"):
        post(client, "/departments/", {"name": name})
    response = client.get(BASE + "/departments/?limit=2&offset=1").json()
    assert [item["name"] for item in response["items"]] == ["B", "C"]
    assert response["total"] == 3
    assert client.get(BASE + "/departments/?offset=100").json()["total"] == 3
    assert client.get(BASE + "/departments/?limit=1000").status_code == 422


def test_noop_patch_does_not_add_audit_events(admin, department):
    _, client = admin
    before = fetch_one("SELECT COUNT(*) AS n FROM audit_events")["n"]
    assert patch(client, f"/departments/{department}/", {"name": "Engineering"}).status_code == 200
    assert fetch_one("SELECT COUNT(*) AS n FROM audit_events")["n"] == before


def test_user_and_employee_lists_catalog_and_reporting_tree(admin, staff, employee_record, department):
    operator, client = admin
    admin_employee = employee_record(operator.id)
    ordinary, ordinary_client = staff(role="employee")
    employee_id = employee_record(ordinary.id, manager_id=admin_employee)
    _, limited_admin = staff(role="admin")
    assert client.get(BASE + "/users/?limit=1&offset=100").json()["total"] == 3
    assert len(client.get(BASE + "/users/?limit=1").json()["items"]) == 1
    assert client.get(BASE + f"/users/{ordinary.id}/").json()["permissions"] == sorted(P.expand(["ai.use"]))
    assert "departments.manage" in {p["key"] for p in client.get(BASE + "/permissions/").json()}
    assert client.get(BASE + f"/departments/{department}/").status_code == 200
    assert client.get(BASE + "/employees/").json()["total"] == 2
    # Admins can read their own record and ordinary records, not a super admin's private profile.
    limited = limited_admin.get(BASE + "/employees/").json()
    assert [item["id"] for item in limited["items"]] == [str(employee_id)]
    assert limited_admin.get(BASE + f"/employees/{admin_employee}/").status_code == 404
    tree = client.get(BASE + "/reporting-tree/").json()
    assert {row["id"] for row in tree} == {str(admin_employee), str(employee_id)}
    assert not any("phone" in row or "address" in row for row in tree)
    assert ordinary_client.get(BASE + "/reporting-tree/").status_code == 403
    assert ordinary_client.get(BASE + "/departments/").status_code == 403


@pytest.mark.parametrize("changes", [
    {"joined_on": None}, {"left_on": "2010-01-01"}, {"personal_email": "bad-email"},
])
def test_invalid_employee_changes_leave_record_unchanged(admin, staff, employee_record, changes):
    _, client = admin
    user, _ = staff(role="employee")
    employee_id = employee_record(user.id)
    before = fetch_one("SELECT * FROM employees WHERE id = %s", (employee_id,))
    assert patch(client, f"/employees/{employee_id}/", changes).status_code == 400
    assert fetch_one("SELECT * FROM employees WHERE id = %s", (employee_id,)) == before


def test_inactive_accounts_and_retired_teams_cannot_receive_employee_assignments(admin, staff, department, lead):
    _, client = admin
    user, _ = staff(role="employee")
    team = post(client, "/teams/", {"name": "Team", "department_id": str(department), "manager_id": lead}).json()
    assert patch(client, f"/teams/{team['id']}/", {"is_active": False}).status_code == 200
    values = {"user_id": str(user.id), "job_title": "Engineer", "joined_on": "2020-01-01"}
    assert post(client, "/employees/", {**values, "team_id": team["id"]}).status_code == 400
    execute("UPDATE users SET is_active = FALSE WHERE id = %s", (user.id,))
    assert post(client, "/employees/", values).status_code == 400


def test_child_subtree_can_be_detached_when_moved_to_another_department(admin, department, lead):
    _, client = admin
    root = post(client, "/teams/", {"name": "Root", "department_id": str(department), "manager_id": lead}).json()
    child = post(client, "/teams/", {"name": "Child", "department_id": str(department), "parent_team_id": root["id"], "manager_id": lead}).json()
    target = post(client, "/departments/", {"name": "Other"}).json()
    response = patch(client, f"/teams/{child['id']}/", {"department_id": target["id"], "parent_team_id": None})
    assert response.status_code == 200
    assert response.json()["parent_team_id"] is None
    assert client.get(BASE + f"/teams/?department_id={target['id']}").json()["total"] == 1


def test_organization_write_rolls_back_when_audit_fails(admin, department, monkeypatch):
    _, client = admin

    def unavailable(**kwargs):
        raise RuntimeError("Audit storage unavailable")

    monkeypatch.setattr("apps.people.services.common.record_event", unavailable)
    with pytest.raises(RuntimeError, match="Audit storage unavailable"):
        patch(client, f"/departments/{department}/", {"name": "Changed"})
    assert fetch_one("SELECT name FROM departments WHERE id = %s", (department,))["name"] == "Engineering"


def test_nonexistent_records_and_forbidden_private_updates(admin, staff, employee_record):
    _, client = admin
    for path in (f"/users/{uuid4()}/", f"/departments/{uuid4()}/", f"/teams/{uuid4()}/", f"/employees/{uuid4()}/"):
        assert client.get(BASE + path).status_code == 404
    assert patch(client, f"/users/{uuid4()}/", {"name": "No one"}).status_code == 404
    assert patch(client, f"/teams/{uuid4()}/", {"name": "No team"}).status_code == 404
    assert patch(client, f"/departments/{uuid4()}/", {"name": "No department"}).status_code == 404
    user, _ = staff(role="admin")
    employee_id = employee_record(user.id)
    _, limited = staff(role="admin")
    assert patch(limited, f"/employees/{employee_id}/", {"job_title": "Changed"}).status_code == 403


def test_interviewer_lookup_is_available_only_for_authorized_schedulers(staff, employee_record):
    _, client = staff(role="employee", permissions={"interviews.schedule"})
    interviewer, _ = staff(role="employee", permissions={"interviews.take"})
    employee_id = employee_record(interviewer.id)
    assert [row["id"] for row in client.get(BASE + "/directory/?permission=interviews.take").json()["items"]] == [str(employee_id)]
    execute("UPDATE employees SET left_on = '2021-01-01' WHERE id = %s", (employee_id,))
    assert client.get(BASE + "/directory/?permission=interviews.take").json()["items"] == []

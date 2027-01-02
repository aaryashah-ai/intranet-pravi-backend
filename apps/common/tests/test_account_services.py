import json

import pytest
from django.db import connection
from ninja.errors import HttpError

from apps.common import permissions as P
from apps.common.authentication import AuthenticatedUser
from apps.common.queries.users import get_active_user_with_permissions
from apps.common.services.accounts import create_account, deactivate_account, set_user_permission


def insert_actor(*, role, permissions):
    from uuid import uuid4

    actor_id = uuid4()
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO users (id, email, name, role) VALUES (%s, %s, %s, %s)",
            (actor_id, f"{actor_id}@example.test", "Actor", role),
        )
        permissions = P.expand(permissions)
        for permission_key in permissions:
            cursor.execute(
                """
                INSERT INTO user_permissions (user_id, permission_id, granted_by)
                SELECT %s, id, %s FROM permissions WHERE key = %s
                """,
                (actor_id, actor_id, permission_key),
            )
    return AuthenticatedUser(
        id=actor_id,
        email=f"{actor_id}@example.test",
        name="Actor",
        role=role,
        permissions=frozenset(permissions),
    )


def insert_target(*, role="employee"):
    from uuid import uuid4

    user_id = uuid4()
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO users (id, email, name, role) VALUES (%s, %s, %s, %s)",
            (user_id, f"{user_id}@example.test", "Target", role),
        )
    return user_id


@pytest.mark.django_db
def test_account_creation_grants_role_defaults():
    actor = insert_actor(role="super_admin", permissions={"people.manage"})

    user_id = create_account(
        actor,
        email="  New.HR@Example.Test ",
        name=" New HR ",
        role="hr",
    )

    created = get_active_user_with_permissions(user_id)
    assert created["email"] == "new.hr@example.test"
    assert created["name"] == "New HR"
    assert {"jobs.manage", "calls.log", "pay.view", "leave.manage"} <= set(created["permissions"])
    assert {"people.manage", "departments.manage"} <= set(created["permissions"])


@pytest.mark.django_db
@pytest.mark.parametrize("role", ["hr", "admin"])
@pytest.mark.parametrize("enabled", [True, False])
def test_only_a_super_admin_changes_additional_access(role, enabled):
    actor = insert_actor(role=role, permissions={"people.manage", "jobs.manage"})
    target_id = insert_target()

    with pytest.raises(HttpError, match="Only a super admin") as error:
        set_user_permission(actor, target_user_id=target_id, permission_key="jobs.manage", enabled=enabled)

    assert error.value.status_code == 403


@pytest.mark.django_db
def test_super_admin_gives_additional_access_without_holding_it():
    actor = insert_actor(role="super_admin", permissions={"people.manage"})
    target_id = insert_target()

    set_user_permission(actor, target_user_id=target_id, permission_key="candidates.manage", enabled=True)

    assert get_active_user_with_permissions(target_id)["permissions"] == sorted(P.expand(["candidates.manage"]))


@pytest.mark.django_db
def test_admin_cannot_change_an_admin_account():
    actor = insert_actor(role="admin", permissions={"people.manage", "jobs.manage"})
    target_id = insert_target(role="admin")

    with pytest.raises(HttpError) as error:
        set_user_permission(actor, target_user_id=target_id, permission_key="jobs.manage", enabled=False)

    assert error.value.status_code == 403


@pytest.mark.django_db
def test_user_cannot_change_own_permissions():
    actor = insert_actor(role="super_admin", permissions={"people.manage", "jobs.manage"})

    with pytest.raises(HttpError) as error:
        set_user_permission(actor, target_user_id=actor.id, permission_key="jobs.manage", enabled=False)

    assert error.value.status_code == 403


@pytest.mark.django_db
def test_calls_log_can_only_be_granted_to_hr():
    actor = insert_actor(role="super_admin", permissions={"people.manage"})
    target_id = insert_target(role="employee")

    with pytest.raises(HttpError) as error:
        set_user_permission(actor, target_user_id=target_id, permission_key="calls.log", enabled=True)

    assert error.value.status_code == 400


@pytest.mark.django_db
def test_admin_cannot_deactivate_super_admin():
    actor = insert_actor(role="admin", permissions={"people.manage"})
    target_id = insert_target(role="super_admin")

    with pytest.raises(HttpError) as error:
        deactivate_account(actor, target_user_id=target_id)

    assert error.value.status_code == 403


@pytest.mark.django_db
def test_super_admin_can_deactivate_another_super_admin_and_leave_one_active():
    actor = insert_actor(role="super_admin", permissions={"people.manage"})
    target_id = insert_target(role="super_admin")

    assert deactivate_account(actor, target_user_id=target_id) is True
    assert get_active_user_with_permissions(target_id) is None
    assert get_active_user_with_permissions(actor.id) is not None


@pytest.mark.django_db
def test_account_cannot_deactivate_itself():
    actor = insert_actor(role="super_admin", permissions={"people.manage"})

    with pytest.raises(HttpError) as error:
        deactivate_account(actor, target_user_id=actor.id)

    assert error.value.status_code == 403


@pytest.mark.django_db
def test_role_access_cannot_be_removed_one_by_one():
    actor = insert_actor(role="super_admin", permissions={"people.manage"})
    user_id = create_account(actor, email="hr@example.test", name="HR", role="hr")
    before = get_active_user_with_permissions(user_id)["permissions"]
    with pytest.raises(HttpError, match="comes with the role") as error:
        set_user_permission(actor, target_user_id=user_id, permission_key="pay.view", enabled=False)
    assert error.value.status_code == 400
    assert get_active_user_with_permissions(user_id)["permissions"] == before


@pytest.mark.django_db
def test_call_logging_requires_pay_access():
    actor = insert_actor(role="super_admin", permissions={"people.manage"})
    target_id = insert_target(role="hr")
    with pytest.raises(HttpError, match="Grant calls.read"):
        set_user_permission(actor, target_user_id=target_id, permission_key="calls.log", enabled=True)
    set_user_permission(actor, target_user_id=target_id, permission_key="pay.view", enabled=True)
    set_user_permission(actor, target_user_id=target_id, permission_key="calls.log", enabled=True)
    assert get_active_user_with_permissions(target_id)["permissions"] == sorted(P.expand(["calls.log", "pay.view"]))


@pytest.mark.django_db
def test_permission_audit_records_actual_changes_and_omits_personal_data():
    from apps.common.db.queries import fetch_all

    actor = insert_actor(role="super_admin", permissions={"people.manage"})
    target_id = insert_target()
    for enabled in (True, True, False, False):
        set_user_permission(actor, target_user_id=target_id, permission_key="reviews.do", enabled=enabled)
    events = fetch_all("SELECT * FROM audit_events WHERE entity_id = %s ORDER BY at", (str(target_id),))
    assert len(events) == 2
    assert {event["action"] for event in events} == {"permission.granted", "permission.revoked"}
    for event in events:
        assert event["actor_id"] == actor.id
        new_value = json.loads(event["new_value"])
        old_value = json.loads(event["old_value"])
        assert new_value["permission"] == "my_reviews.update"
        assert new_value["enabled"] != old_value["enabled"]
        assert set(new_value) == {"permission", "enabled"}


@pytest.mark.django_db
def test_account_creation_audits_default_grants_including_departments():
    from apps.common.db.queries import fetch_all

    actor = insert_actor(role="super_admin", permissions={"people.manage"})
    user_id = create_account(actor, email="new-admin@example.test", name="Admin", role="admin")
    created = get_active_user_with_permissions(user_id)
    assert "departments.manage" in created["permissions"]
    assert "calls.log" not in created["permissions"]
    events = fetch_all("SELECT * FROM audit_events WHERE entity_id = %s", (str(user_id),))
    new = set(created["permissions"]) - P.OLD  # The old ones only follow, without events of their own.
    assert len(events) == len(new) + 1
    assert {json.loads(event["new_value"])["permission"] for event in events
            if event["action"] == "permission.granted"} == new


@pytest.mark.django_db
def test_deactivation_audited_once():
    from apps.common.db.queries import fetch_all

    actor = insert_actor(role="super_admin", permissions={"people.manage"})
    target_id = insert_target()
    assert deactivate_account(actor, target_user_id=target_id)
    assert not deactivate_account(actor, target_user_id=target_id)
    events = fetch_all("SELECT * FROM audit_events WHERE entity_id = %s", (str(target_id),))
    assert len(events) == 1
    assert json.loads(events[0]["new_value"]) == {"is_active": False}


@pytest.mark.django_db
def test_permission_change_rolls_back_when_audit_write_fails(monkeypatch):
    actor = insert_actor(role="super_admin", permissions={"people.manage"})
    target_id = insert_target()

    def fail_audit(**kwargs):
        raise RuntimeError("Audit unavailable")

    monkeypatch.setattr("apps.common.services.accounts.record_event", fail_audit)
    with pytest.raises(RuntimeError, match="Audit unavailable"):
        set_user_permission(actor, target_user_id=target_id, permission_key="reviews.do", enabled=True)
    assert get_active_user_with_permissions(target_id)["permissions"] == []

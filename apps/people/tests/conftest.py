import pytest
from django.test import Client

from apps.common import permissions as P
from apps.common.authentication import AuthenticatedUser
from apps.common.db.queries import fetch_all, fetch_one
from apps.common.tests.test_authentication import create_user, login_session


@pytest.fixture(autouse=True)
def company_domain(settings):
    settings.GOOGLE_ALLOWED_DOMAINS = ("example.test",)


@pytest.fixture
def staff():
    def make(*, role="super_admin", permissions=None):
        if permissions is None:
            permissions = {row["key"] for row in fetch_all(
                "SELECT key FROM permissions WHERE default_roles ? %s", (role,),
            )}
        user_id = create_user(role=role, permissions=permissions)
        client = Client()
        login_session(client, user_id)
        actor = AuthenticatedUser(user_id, f"{user_id}@example.test", "Test User", role, frozenset(P.expand(permissions)))
        return actor, client
    return make


@pytest.fixture
def admin(staff):
    return staff()


@pytest.fixture
def department():
    return fetch_one("INSERT INTO departments (name) VALUES ('Engineering') RETURNING id")["id"]


@pytest.fixture
def employee_record():
    def create(user_id, *, team_id=None, manager_id=None):
        return fetch_one("""INSERT INTO employees
            (user_id, job_title, joined_on, team_id, manager_id, phone, address)
            VALUES (%s, 'Engineer', '2020-01-01', %s, %s, 'private-phone', 'private-address') RETURNING id""",
            (user_id, team_id, manager_id))["id"]
    return create

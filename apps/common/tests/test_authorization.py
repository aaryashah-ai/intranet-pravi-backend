from uuid import uuid4

import pytest
from ninja.errors import HttpError

from apps.common.authentication import AuthenticatedUser
from apps.common.authorization import has_permission, require_permission


@pytest.fixture
def user_with_permissions():
    return AuthenticatedUser(
        id=uuid4(),
        email="employee@example.test",
        name="Test Employee",
        role="employee",
        permissions=frozenset({"reviews.do"}),
    )


def test_has_permission_checks_explicit_grant(user_with_permissions):
    assert has_permission(user_with_permissions, "reviews.do")
    assert not has_permission(user_with_permissions, "jobs.manage")


def test_require_permission_allows_explicit_grant(user_with_permissions):
    require_permission(user_with_permissions, "reviews.do")


def test_require_permission_rejects_missing_grant(user_with_permissions):
    with pytest.raises(HttpError) as error:
        require_permission(user_with_permissions, "jobs.manage")

    assert error.value.status_code == 403

"""
Tests that logging out and in again leads every user to the entry point
matching their role: experts to their review view, everyone else to the admin.
"""

from __future__ import annotations

import pytest
from django.contrib.auth.models import Group, Permission, User
from django.contrib.auth.views import redirect_to_login
from django.test import Client
from django.urls import reverse

pytestmark = pytest.mark.django_db

PASSWORD = "password"


def _user_in_group_with(*codenames: str) -> User:
    """
    Create a user whose only group grants exactly the given cmsv2 permissions.
    """
    group = Group.objects.create(name=f"group-with-{'-'.join(codenames)}")
    group.permissions.set(
        Permission.objects.filter(
            content_type__app_label="cmsv2", codename__in=codenames
        )
    )
    user = User.objects.create_user(
        f"user-with-{'-'.join(codenames)}", password=PASSWORD
    )
    user.groups.add(group)
    return user


@pytest.mark.parametrize("logout_url_name", ["admin:logout", "expert_access:logout"])
def test_logout_redirects_to_root(logout_url_name: str) -> None:
    client = Client()
    client.force_login(User.objects.create_superuser("admin"))

    response = client.post(reverse(logout_url_name))

    assert response.status_code == 302
    assert response["Location"] == "/"


def test_root_sends_anonymous_user_to_login_and_back() -> None:
    response = Client().get("/")

    assert response.status_code == 302
    assert response["Location"] == redirect_to_login("/").url


def test_login_without_next_redirects_to_root() -> None:
    user = _user_in_group_with("can_review")

    response = Client().post(
        reverse("admin:login"), {"username": user.username, "password": PASSWORD}
    )

    assert response.status_code == 302
    assert response["Location"] == "/"


@pytest.mark.parametrize(
    "codenames, expected_url_name",
    [
        (("can_review",), "expert_access:index"),
        (("can_review", "view_word"), "expert_access:index"),
        (("view_word",), "admin:index"),
    ],
)
def test_root_redirects_by_role(
    codenames: tuple[str, ...], expected_url_name: str
) -> None:
    client = Client()
    client.force_login(_user_in_group_with(*codenames))

    response = client.get("/")

    assert response.status_code == 302
    assert response["Location"] == reverse(expected_url_name)


def test_root_redirects_superuser_with_review_permission_to_admin() -> None:
    superuser = User.objects.create_superuser("admin")
    superuser.user_permissions.add(Permission.objects.get(codename="can_review"))
    client = Client()
    client.force_login(superuser)

    response = client.get("/")

    assert response.status_code == 302
    assert response["Location"] == reverse("admin:index")


def test_expert_logging_in_after_superuser_logout_reaches_review_view() -> None:
    expert = _user_in_group_with("can_review")
    client = Client()
    client.force_login(User.objects.create_superuser("admin"))

    response = client.post(reverse("admin:logout"), follow=True)
    login_url = response.redirect_chain[-1][0]
    response = client.post(
        login_url,
        {"username": expert.username, "password": PASSWORD},
        follow=True,
    )

    assert response.redirect_chain[-1][0] == reverse("expert_access:review")

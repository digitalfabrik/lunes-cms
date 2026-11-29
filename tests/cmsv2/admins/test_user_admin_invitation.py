"""
Tests for the "Resend invitation email" action of the user admin and for
"forgot password" on accounts that were invited but have no password yet.
"""

from __future__ import annotations

import re
import smtplib
from typing import Any, TYPE_CHECKING
from unittest import mock

import pytest
from django.contrib.auth.models import Permission, User
from django.core.mail import EmailMessage
from django.test import Client
from django.urls import reverse
from django.utils import timezone

if TYPE_CHECKING:
    from django.test.client import _MonkeyPatchedWSGIResponse

pytestmark = pytest.mark.django_db


@pytest.fixture(name="superuser_client")
def fixture_superuser_client(client: Client) -> Client:
    """A client logged in as a superuser, who may run every admin action."""
    superuser = User.objects.create_superuser(
        username="root", email="root@example.com", password="secret"
    )
    client.force_login(superuser)
    return client


def _invited_user(username: str = "invited", **fields: object) -> User:
    """
    A user as the add form creates them: with an email address, an unusable
    password and no login yet. ``fields`` overrides any of those.
    """
    user = User.objects.create_user(
        username=username, email=f"{username}@example.com", password=None
    )
    for name, value in fields.items():
        setattr(user, name, value)
    user.save()
    return user


def _resend(client: Client, *users: User) -> _MonkeyPatchedWSGIResponse:
    return client.post(
        reverse("admin:auth_user_changelist"),
        {
            "action": "resend_invitation",
            "_selected_action": [user.pk for user in users],
        },
        follow=True,
    )


def _messages(response: _MonkeyPatchedWSGIResponse) -> dict[str, str]:
    """The admin messages shown after the action, keyed by their level."""
    return {message.level_tag: str(message) for message in response.context["messages"]}


def test_pending_invitation_is_resent(
    superuser_client: Client, mailoutbox: list[EmailMessage]
) -> None:
    """A user who was invited but never set a password gets the email again."""
    user = _invited_user()

    response = _resend(superuser_client, user)

    assert [mail.to for mail in mailoutbox] == [[user.email]]
    assert user.username in mailoutbox[0].body
    assert _messages(response) == {"success": "1 invitation email(s) have been sent."}


def test_resent_link_lets_the_user_set_a_password(
    superuser_client: Client, mailoutbox: list[EmailMessage]
) -> None:
    """The link in the email opens a valid set-password page."""
    user = _invited_user()
    _resend(superuser_client, user)
    superuser_client.logout()

    link = re.search(r"https?://\S+", str(mailoutbox[0].body))
    assert link is not None
    response = superuser_client.get(link.group(), follow=True)

    assert response.status_code == 200
    assert response.context["validlink"]


@pytest.mark.parametrize(
    "fields",
    [
        pytest.param({"email": ""}, id="no email address"),
        pytest.param({"is_active": False}, id="inactive"),
        pytest.param({"last_login": timezone.now()}, id="logged in before"),
    ],
)
def test_user_who_is_not_pending_is_skipped(
    superuser_client: Client, mailoutbox: list[EmailMessage], fields: dict[str, Any]
) -> None:
    """
    Users without an email address, deactivated users and users who already
    had access get no invitation, only a warning that they were skipped.

    A user who logged in before and now has an unusable password had it
    disabled on purpose; a new link would let them back in.
    """
    user = _invited_user(**fields)

    response = _resend(superuser_client, user)

    assert not mailoutbox
    messages = _messages(response)
    assert set(messages) == {"warning"}
    assert messages["warning"].startswith("1 user(s) were skipped")


def test_user_with_password_is_skipped(
    superuser_client: Client, mailoutbox: list[EmailMessage]
) -> None:
    """A user who already set a password should use "forgot password" instead."""
    user = _invited_user()
    user.set_password("sup3rSecret!pw")
    user.save()

    response = _resend(superuser_client, user)

    assert not mailoutbox
    assert set(_messages(response)) == {"warning"}


def test_mixed_selection_reports_sent_and_skipped(
    superuser_client: Client, mailoutbox: list[EmailMessage]
) -> None:
    """Only the pending invitations are sent, the rest are counted as skipped."""
    pending = [_invited_user("first"), _invited_user("second")]
    inactive = _invited_user("inactive", is_active=False)
    logged_in = _invited_user("logged.in", last_login=timezone.now())

    response = _resend(superuser_client, *pending, inactive, logged_in)

    assert sorted(mail.to[0] for mail in mailoutbox) == sorted(
        user.email for user in pending
    )
    messages = _messages(response)
    assert messages["success"] == "2 invitation email(s) have been sent."
    assert messages["warning"].startswith("2 user(s) were skipped")
    assert "error" not in messages


def test_failed_email_is_reported(
    superuser_client: Client, mailoutbox: list[EmailMessage]
) -> None:
    """An email the mail server rejects is reported as an error, not as sent."""
    user = _invited_user()

    with mock.patch(
        "lunes_cms.cmsv2.admins.user_admin.send_mail",
        side_effect=smtplib.SMTPException,
    ):
        response = _resend(superuser_client, user)

    assert not mailoutbox
    assert _messages(response) == {"error": "1 invitation email(s) could not be sent."}


def test_action_requires_change_permission(
    client: Client, mailoutbox: list[EmailMessage]
) -> None:
    """A user who may only view users cannot send invitations."""
    viewer = User.objects.create_user(
        username="viewer", email="viewer@example.com", password="secret"
    )
    viewer.user_permissions.add(
        Permission.objects.get(content_type__app_label="auth", codename="view_user")
    )
    client.force_login(viewer)
    user = _invited_user()

    _resend(client, user)

    assert not mailoutbox


def _request_password_reset(client: Client, email: str) -> None:
    client.post(reverse("admin_password_reset"), {"email": email})


def test_invited_user_can_request_a_new_link(
    client: Client, mailoutbox: list[EmailMessage]
) -> None:
    """
    An invited user whose link expired or was already used gets a new one
    through "forgot password", which the page for the invalid link sends
    them to. Django's own form ignores accounts without a usable password.
    """
    user = _invited_user()

    _request_password_reset(client, user.email.upper())

    assert [mail.to for mail in mailoutbox] == [[user.email]]


@pytest.mark.parametrize(
    "fields",
    [
        pytest.param({"is_active": False}, id="inactive"),
        pytest.param({"last_login": timezone.now()}, id="logged in before"),
    ],
)
def test_password_reset_ignores_users_who_are_not_pending(
    client: Client, mailoutbox: list[EmailMessage], fields: dict[str, Any]
) -> None:
    """
    A deactivated account, or one whose password an admin disabled after it
    had access, must not get back in through "forgot password".
    """
    user = _invited_user(**fields)

    _request_password_reset(client, user.email)

    assert not mailoutbox


def test_password_reset_still_works_for_users_with_a_password(
    client: Client, mailoutbox: list[EmailMessage]
) -> None:
    """Users with a password get exactly one email, as before."""
    user = User.objects.create_user(
        username="editor", email="editor@example.com", password="sup3rSecret!pw"
    )

    _request_password_reset(client, user.email)

    assert [mail.to for mail in mailoutbox] == [[user.email]]

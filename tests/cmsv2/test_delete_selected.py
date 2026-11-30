from __future__ import annotations

import re
from collections.abc import Sequence
from typing import TYPE_CHECKING

import pytest
from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME
from django.contrib.auth import get_user_model
from django.db.models import Model
from django.test.client import Client
from django.urls import reverse
from pytest_django import Settings

from lunes_cms.cmsv2.models import Job, Unit, Word

if TYPE_CHECKING:
    # Client.post() returns this test-only response subclass (adds .content,
    # .context, .json(), etc.) — it doesn't inherit from HttpResponse, only
    # from the shared HttpResponseBase, so HttpResponse would be the wrong type.
    from django.test.client import _MonkeyPatchedWSGIResponse


@pytest.fixture(name="admin_client")
def admin_client_fixture(settings: Settings) -> Client:
    """
    Create an authenticated admin client.

    :param settings: The pytest-django settings fixture
    :type settings: django.conf.LazySettings
    :return: Client logged in as superuser
    :rtype: django.test.client.Client
    """
    settings.ALLOWED_HOSTS = ["testserver"]
    user = get_user_model().objects.create_superuser(
        username="admin",
        email="admin@example.com",
        password="password",
    )
    client = Client()
    client.force_login(user)
    return client


def post_delete_selected_confirmation(
    admin_client: Client,
    model_name: str,
    objects: Sequence[Model],
    post: bool = False,
) -> _MonkeyPatchedWSGIResponse:
    """
    Post the admin delete-selected action for objects of a CMS model.

    :param admin_client: Logged-in Django test client
    :type admin_client: django.test.client.Client
    :param model_name: Admin URL model name
    :type model_name: str
    :param objects: Selected model objects
    :type objects: ~collections.abc.Sequence[django.db.models.Model]
    :param post: Whether to confirm deletion
    :type post: bool
    :return: Admin response
    :rtype: django.http.HttpResponse
    """
    data = {
        "action": "delete_selected",
        ACTION_CHECKBOX_NAME: [obj.pk for obj in objects],
    }
    if post:
        data["post"] = "yes"
    return admin_client.post(reverse(f"admin:cmsv2_{model_name}_changelist"), data)


@pytest.mark.django_db()
def test_delete_selected_single_job_shows_selected_name(
    admin_client: Client,
) -> None:
    """
    Verify that the bulk delete confirmation shows a single selected job name.

    :param admin_client: Logged-in Django test client
    :type admin_client: django.test.client.Client
    """
    job = Job.objects.create(name="Electrical Engineering")

    response = post_delete_selected_confirmation(admin_client, "job", [job])

    content = response.content.decode()
    assert response.status_code == 200
    assert "Electrical Engineering" in content
    assert '""? It eventually will delete' not in content


@pytest.mark.django_db()
def test_delete_selected_three_words_shows_all_selected_names(
    admin_client: Client,
) -> None:
    """
    Verify that three selected words are all listed on the confirmation page.

    :param admin_client: Logged-in Django test client
    :type admin_client: django.test.client.Client
    """
    words = [
        Word.objects.create(word=f"Tool {index}", singular_article=1)
        for index in range(1, 4)
    ]

    response = post_delete_selected_confirmation(admin_client, "word", words)

    content = response.content.decode()
    assert response.status_code == 200
    for word in words:
        assert word.word in content
    assert "more objects will be deleted" not in content


@pytest.mark.django_db()
def test_delete_selected_five_units_shows_first_three_and_remainder(
    admin_client: Client,
) -> None:
    """
    Verify that five selected units are truncated after three names.

    :param admin_client: Logged-in Django test client
    :type admin_client: django.test.client.Client
    """
    units = [Unit.objects.create(title=f"Unit {index}") for index in range(1, 6)]

    response = post_delete_selected_confirmation(admin_client, "unit", units)

    content = response.content.decode()
    assert response.status_code == 200
    # Unit has no default ordering, so the admin changelist orders by -pk.
    # Only check that exactly three of the five titles are listed.
    listed_titles = [unit.title for unit in units if unit.title in content]
    assert len(listed_titles) == 3
    assert "and 2 more objects will be deleted" in content
    for unit in units:
        assert re.search(
            rf'name="{re.escape(ACTION_CHECKBOX_NAME)}"\s+value="{unit.pk}"',
            content,
        )


@pytest.mark.django_db()
def test_delete_selected_post_deletes_full_selected_queryset(
    admin_client: Client,
) -> None:
    """
    Verify that confirming the action deletes every selected object.

    :param admin_client: Logged-in Django test client
    :type admin_client: django.test.client.Client
    """
    units = [Unit.objects.create(title=f"Unit {index}") for index in range(1, 6)]

    response = post_delete_selected_confirmation(admin_client, "unit", units, post=True)

    assert response.status_code == 302
    assert not Unit.objects.filter(pk__in=[unit.pk for unit in units]).exists()

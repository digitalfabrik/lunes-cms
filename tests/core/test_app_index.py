"""
Tests for the admin's app-index breadcrumb links (issue #896).

Following an app's breadcrumb link renders that app's own index page, for
which Django's ``AdminSite.app_index`` view passes ``app_label`` to
``AdminSite.get_app_list``. A custom ``get_app_list`` that didn't accept this
argument once crashed with a ``TypeError`` that surfaced to users as a
500 Server Error.
"""

from __future__ import annotations

import pytest
from django.test import Client
from django.urls import reverse


@pytest.mark.parametrize("app_label", ["cmsv2", "auth"])
@pytest.mark.django_db()
def test_app_index_page_does_not_error(admin_client: Client, app_label: str) -> None:
    """Following an app's breadcrumb link (its app-index page) must render,
    not crash — this is exactly what a user does when clicking the parent
    category in the breadcrumb trail."""
    response = admin_client.get(reverse("admin:app_list", args=[app_label]))

    assert response.status_code == 200

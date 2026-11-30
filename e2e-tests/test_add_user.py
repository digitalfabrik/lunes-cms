"""
E2E test: Benutzer:in anlegen — generates user_docs/add_user.md
"""

from __future__ import annotations

from typing import Callable

import pytest
from conftest import DocPage
from playwright.sync_api import expect, Page

USERNAME = "test_lunes_user"


@pytest.mark.e2e
def test_add_user(
    page: Page,
    document: DocPage,
    base_url: str,
    login: None,
    delete_user: Callable,
    email_outbox: Callable[[], str],
    request: pytest.FixtureRequest,
) -> None:
    request.addfinalizer(lambda: delete_user(USERNAME))
    with document.step(
        "Benutzer-Bereich öffnen",
        description='Klicken Sie im linken Navigationsmenü im Bereich **„Authentifizierung und Autorisierung"** auf **„Benutzer"**.',
    ):
        page.get_by_role("link", name="Benutzer", exact=True).click()
        expect(page).to_have_url(f"{base_url}/de/admin/auth/user/")

    with document.step(
        "Neuen Benutzer anlegen",
        description='Klicken Sie oben rechts auf **„Benutzer hinzufügen"**.',
    ):
        page.get_by_role("link", name="Benutzer hinzufügen").click()
        expect(page).to_have_url(f"{base_url}/de/admin/auth/user/add/")

    with document.step(
        "Benutzerdaten eingeben",
        description="Geben Sie einen **Benutzernamen** und eine **E-Mail-Adresse** ein. Ein Passwort vergeben Sie nicht: Der neue Benutzer legt es selbst über den Link in der Einladungs-E-Mail fest.",
    ):
        page.fill("[name=username]", USERNAME)
        page.fill("[name=email]", f"{USERNAME}@example.com")

    with document.step(
        "Benutzer speichern",
        description='Klicken Sie auf **„Speichern"**, um den neuen Benutzer anzulegen. Er erhält automatisch eine E-Mail mit einem Link, über den er sein Passwort festlegt.',
    ):
        page.click("[name=_save]")
        expect(page.locator(".alert-success")).to_be_visible()
        assert USERNAME in email_outbox()

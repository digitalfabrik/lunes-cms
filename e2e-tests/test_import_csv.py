"""
E2E test: import csv — generates user_docs/import_csv.md
"""

from __future__ import annotations

from typing import Callable

import pytest
from conftest import DocPage, REPO_ROOT
from playwright.sync_api import expect, Page

JOB_NAME = "Eisverkäufer/-in"
CSV_FILE = REPO_ROOT / "sample-data" / "import_words.csv"
WORD_WITH_ALTERNATIVE = "Schraubenzieher"
ALTERNATIVE_WORD = "Schraubendreher"


def _delete_all_listed(page: Page, changelist_url: str) -> None:
    """
    Deletes every object a filtered admin changelist shows. The words and
    units of the sample CSV also exist in the test data, so they can't be
    deleted by name.
    """
    page.goto(changelist_url)
    if page.locator("#result_list tbody tr").count() == 0:
        return
    page.locator("#action-toggle").check()
    page.evaluate("""
        const select = document.querySelector('select[name=action]');
        select.value = 'delete_selected';
        $(select).trigger('change');
    """)
    page.click("button[name=index][value='0']")
    page.locator("input[type=submit]").click()
    expect(page.locator(".alert-success")).to_be_visible()


@pytest.mark.e2e
def test_import_csv(
    page: Page,
    document: DocPage,
    base_url: str,
    login: None,
    add_job: Callable,
    delete_job: Callable,
    request: pytest.FixtureRequest,
) -> None:
    request.addfinalizer(lambda: delete_job(JOB_NAME))
    add_job(JOB_NAME)

    jobs_link = page.locator("a.nav-link[href='/de/admin/cmsv2/job/']")
    jobs_link.scroll_into_view_if_needed()
    jobs_link.click()
    expect(page).to_have_url(f"{base_url}/de/admin/cmsv2/job/")
    with document.step(
        "Berufe öffnen",
        description="Scrollen Sie im linken Navigationsmenü zu **Beruf** und klicken Sie darauf.",
    ):
        pass

    with document.step(
        "CSV-Import öffnen",
        description='Klicken Sie oben rechts auf den Button **„CSV importieren"**.',
    ):
        page.click("a[href='/de/admin/cmsv2/jobs/import-csv/']")
        expect(page).to_have_url(f"{base_url}/de/admin/cmsv2/jobs/import-csv/")

    job_id = page.locator("[name=job] option", has_text=JOB_NAME).get_attribute("value")
    request.addfinalizer(
        lambda: _delete_all_listed(
            page, f"{base_url}/de/admin/cmsv2/unit/?jobs__id__exact={job_id}"
        )
    )
    request.addfinalizer(
        lambda: _delete_all_listed(
            page, f"{base_url}/de/admin/cmsv2/word/?job={job_id}"
        )
    )

    page.locator("[name=job]").select_option(label=JOB_NAME, force=True)
    page.set_input_files("[name=csv_file]", str(CSV_FILE))
    with document.step(
        "Beruf und Datei auswählen",
        description='Wählen Sie den Beruf aus und laden Sie unter **„CSV Datei auswählen"** die CSV-Datei hoch.',
    ):
        pass

    submit = page.get_by_role("button", name="Import starten")
    submit.scroll_into_view_if_needed()
    with document.step(
        "Import starten",
        description='Klicken Sie auf **„Import starten"**. Beispielsätze, Audios und Bilder werden anschließend im Hintergrund generiert.',
    ):
        submit.click()

    with document.step(
        "Erfolg — Vokabeln wurden importiert",
        description="Sie werden zum Beruf weitergeleitet, und eine Meldung zeigt, wie viele Vokabeln und Einheiten angelegt wurden.",
    ):
        expect(page).to_have_url(f"{base_url}/de/admin/cmsv2/job/{job_id}/change/")
        expect(page.locator(".alert-success")).to_contain_text("Import erfolgreich")

    page.goto(f"{base_url}/de/admin/cmsv2/word/?job={job_id}")
    page.get_by_role("link", name=WORD_WITH_ALTERNATIVE, exact=True).click()
    expect(page.locator("[name=alternative_words-0-alt_word]")).to_have_value(
        ALTERNATIVE_WORD
    )

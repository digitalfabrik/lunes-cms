"""
Tests for the filter bar on the change lists of the cmsv2 admin (#891).
"""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest
from django.contrib.auth import get_user_model
from django.test import Client

from lunes_cms.cmsv2.admins.filter_bar import FilterGroup
from lunes_cms.cmsv2.models import Job, Unit, Word
from lunes_cms.cmsv2.templatetags.cmsv2_filter_bar import (
    BarFilter,
    FilterOption,
    group_filters,
)

WORD_LIST_URL = "/en/admin/cmsv2/word/"


@pytest.fixture
def admin_client(db: None) -> Client:
    user = get_user_model().objects.create_superuser(
        username="filter-bar-admin", password="password"
    )
    client = Client()
    client.force_login(user)
    return client


@pytest.fixture
def words(db: None) -> list[Word]:
    Job.objects.create(name="Elektroniker/-in")
    return [
        Word.objects.create(word="Hammer", singular_article=1),
        Word.objects.create(word="Zange", singular_article=2),
    ]


def _chips(html: str) -> list[str]:
    """The text of the active filter chips"""
    chips = re.findall(r'<li class="filter-bar__chip">(.*?)</li>', html, re.S)
    return [
        re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", chip)).replace(" :", ":").strip()
        for chip in chips
    ]


def test_word_list_shows_labeled_search_and_primary_filters(
    admin_client: Client, words: list[Word]
) -> None:
    html = admin_client.get(WORD_LIST_URL).content.decode()

    assert '<label for="searchbar"' in html
    assert 'placeholder="Search by word"' in html
    for dom_id, label in [
        ("filter-bar-job", "Job"),
        ("filter-bar-unit", "Unit"),
        ("filter-bar-word-type", "Word type"),
    ]:
        assert re.search(rf'<label for="{dom_id}"[^>]*>{label}</label>', html)
    # Jazzmin's unlabeled dropdowns with two empty options are gone.
    assert "search-filter" not in html
    assert "---------</option>" not in html.split('id="changelist-form"')[0]
    # Without hidden active filters the panel starts closed.
    assert 'id="filter-bar-panel" class="filter-bar__panel" hidden' in html
    assert _chips(html) == []
    assert "2 Words" in html


def test_active_filter_is_listed_as_chip_and_opens_the_panel(
    admin_client: Client, words: list[Word]
) -> None:
    html = admin_client.get(
        WORD_LIST_URL, {"has_image": "no", "q": "Ham"}
    ).content.decode()

    assert _chips(html) == ["Image: Without image", "Search term: Ham"]
    assert 'id="filter-bar-panel" class="filter-bar__panel">' in html
    assert re.search(r'class="form-select filter-bar__select--active"', html)
    assert "1 of 2 Words" in html


def test_quick_view_is_marked_when_its_filters_are_applied(
    admin_client: Client, words: list[Word]
) -> None:
    html = admin_client.get(WORD_LIST_URL, {"has_image": "no"}).content.decode()

    assert re.search(
        r'class="filter-bar__view filter-bar__view--active" aria-current="true">'
        r"Missing image</a>",
        html,
    )


def test_clear_all_keeps_the_order(admin_client: Client, words: list[Word]) -> None:
    html = admin_client.get(
        WORD_LIST_URL, {"has_image": "no", "o": "-1", "q": "Ham"}
    ).content.decode()

    assert '<a href="?o=-1" class="filter-bar__clear">' in html


def test_unknown_filter_value_is_shown_instead_of_any(
    admin_client: Client, words: list[Word]
) -> None:
    html = admin_client.get(WORD_LIST_URL, {"job": "999999"}).content.decode()

    assert _chips(html) == ["Job: 999999"]


def test_empty_result_offers_to_clear_the_filters(
    admin_client: Client, words: list[Word]
) -> None:
    html = admin_client.get(WORD_LIST_URL, {"q": "does-not-exist"}).content.decode()

    assert "No Words match these filters" in html
    assert "Clear all filters" in html


def _bar_filter(filter_id: str) -> BarFilter:
    return BarFilter(
        id=filter_id,
        title=filter_id,
        options=[FilterOption("Any", "?", True)],
        active_label=None,
        clear_url="?",
    )


def test_filters_missing_from_the_configuration_get_a_group_of_their_own() -> None:
    model_admin = SimpleNamespace(
        primary_filters=("job",),
        filter_groups=(FilterGroup("Media", ("has_image",)),),
    )
    cl = SimpleNamespace(model_admin=model_admin)
    filters = {key: _bar_filter(key) for key in ("job", "has_image", "migrated")}

    primary, groups = group_filters(cl, filters)  # type: ignore[arg-type]

    assert [f.id for f in primary] == ["job"]
    assert [(str(g["title"]), [f.id for f in g["filters"]]) for g in groups] == [
        ("Media", ["has_image"]),
        ("Other filters", ["migrated"]),
    ]


def test_without_configuration_all_filters_are_primary() -> None:
    cl = SimpleNamespace(model_admin=SimpleNamespace())
    filters = {key: _bar_filter(key) for key in ("job", "unit")}

    primary, groups = group_filters(cl, filters)  # type: ignore[arg-type]

    assert [f.id for f in primary] == ["job", "unit"]
    assert not groups


def test_review_quick_views_skip_words_without_the_asset(
    admin_client: Client, words: list[Word]
) -> None:
    # Both words are not checked, but only the first one has audio and an
    # image. A missing asset is not something to review.
    Word.objects.filter(pk=words[0].pk).update(
        audio="audio/hammer.mp3", image="images/hammer.png"
    )

    for params in [
        {"audio_check_status__exact": "NOT_CHECKED", "has_audio": "yes"},
        {"image_check_status__exact": "NOT_CHECKED", "has_image": "yes"},
    ]:
        html = admin_client.get(WORD_LIST_URL, params).content.decode()
        results = html.split('id="result_list"')[1]

        assert "Hammer" in results
        assert "Zange" not in results
        assert "1 of 2 Words" in html


def test_example_sentence_review_quick_view_skips_words_without_a_sentence(
    admin_client: Client, words: list[Word]
) -> None:
    # Both words are not checked, but only the first one has an example
    # sentence. A missing sentence is not something to review.
    Word.objects.filter(pk=words[0].pk).update(
        example_sentence="Der Hammer liegt auf dem Tisch."
    )
    Word.objects.filter(pk=words[1].pk).update(example_sentence="  ")

    html = admin_client.get(
        WORD_LIST_URL,
        {
            "example_sentence_check_status__exact": "NOT_CHECKED",
            "has_example_sentence": "yes",
        },
    ).content.decode()
    results = html.split('id="result_list"')[1]

    assert "Hammer" in results
    assert "Zange" not in results
    assert "1 of 2 Words" in html


def test_unit_of_another_job_is_neither_shown_as_active_nor_resubmitted(
    admin_client: Client, words: list[Word]
) -> None:
    # After switching the job, the unit of the previous job is still in the
    # query string, but the unit filter ignores it.
    baker = Job.objects.create(name="Baker")
    care = Unit.objects.create(title="Care")

    response = admin_client.get(WORD_LIST_URL, {"job": baker.pk, "unit": care.pk})
    html = response.content.decode()
    unit_filter = next(
        bar_filter
        for bar_filter in response.context["primary"]
        if bar_filter.id == "unit"
    )

    assert not unit_filter.active
    assert 'type="hidden" name="unit"' not in html
    assert 'type="hidden" name="job"' in html

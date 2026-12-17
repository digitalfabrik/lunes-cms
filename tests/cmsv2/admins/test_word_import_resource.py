"""
Tests for the CSV word import resource (column mapping, row parsing, full import).
Covers the re-import workflow described in issue #775.
"""

from __future__ import annotations

import logging
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, User
from django.db.models import QuerySet
from tablib import Dataset

from lunes_cms.cmsv2.admins.word_import_resource import (
    _build_column_mapping,
    import_words_from_csv,
    map_plural_article_to_int,
    map_word_type,
    parse_alternative_words,
    parse_row,
    ParsedRow,
    RowResult,
    validate_header_structure,
)
from lunes_cms.cmsv2.models import AlternativeWord, Area, SingularArticle, Unit, Word
from lunes_cms.cmsv2.models.job import Job

# ---------------------------------------------------------------------------
# Column mapping
# ---------------------------------------------------------------------------


def test_german_export_columns_are_mapped() -> None:
    """German column names produced by the exporter are recognised."""
    mapping = _build_column_mapping()
    assert mapping["Einheit"] == "unit"
    assert mapping["Vokabel"] == "word"
    assert mapping["Singularartikel"] == "article"
    assert mapping["Plural"] == "plural"
    assert mapping["Pluralartikel"] == "plural_article"
    assert mapping["Beispielsatz"] == "example"


def test_english_export_columns_are_mapped() -> None:
    """English column names produced by the exporter are recognised."""
    mapping = _build_column_mapping()
    assert mapping["Units"] == "unit"
    assert mapping["Word"] == "word"
    assert mapping["Word type"] == "word_type"
    assert mapping["Singular Article"] == "article"
    assert mapping["Plural"] == "plural"
    assert mapping["Plural Article"] == "plural_article"
    assert mapping["Example sentence"] == "example"


def test_german_word_type_column_is_mapped() -> None:
    """The German "Wortart" header produced by the exporter is recognised."""
    assert _build_column_mapping()["Wortart"] == "word_type"


def test_legacy_column_names_are_mapped() -> None:
    """Legacy column names from older import templates are still recognised."""
    mapping = _build_column_mapping()
    assert mapping["Sinneinheit"] == "unit"
    assert mapping["Sinneseinheit"] == "unit"
    assert mapping["Fachbegriff"] == "word"
    assert mapping["Begriff"] == "word"
    assert mapping["Artikel"] == "article"


# ---------------------------------------------------------------------------
# validate_header_structure
# ---------------------------------------------------------------------------


def test_validate_header_structure_accepts_german_headers() -> None:
    assert validate_header_structure(["Einheit", "Vokabel", "Artikel"]) is None


def test_validate_header_structure_accepts_english_headers() -> None:
    assert validate_header_structure(["Units", "Word", "Singular Article"]) is None


def test_validate_header_structure_does_not_require_optional_columns() -> None:
    """Article, plural, plural article, example sentence and word type all
    have usable defaults — only unit and word are structurally required."""
    assert validate_header_structure(["Einheit", "Vokabel"]) is None


def test_validate_header_structure_rejects_missing_unit_column() -> None:
    assert validate_header_structure(["Vokabel", "Artikel"]) is not None


def test_validate_header_structure_rejects_missing_word_column() -> None:
    error = validate_header_structure(["Einheit", "Artikel"])
    assert error is not None


def test_validate_header_structure_rejects_unrecognised_headers() -> None:
    """A file whose header row matches none of the known columns at all
    (e.g. a non-CSV text file tablib parsed as one giant header) is rejected."""
    error = validate_header_structure(["this is not a csv file at all"])
    assert error is not None


def test_validate_header_structure_rejects_no_headers_at_all() -> None:
    """A completely empty file (tablib reports ``headers=None``) is rejected."""
    assert validate_header_structure(None) is not None


# ---------------------------------------------------------------------------
# map_plural_article_to_int
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value, expected",
    [
        ("die (Plural)", 1),
        ("DIE (PLURAL)", 1),
        ("die", 1),
        ("DIE", 1),
        ("keiner", 0),
        ("", None),
        ("-", None),
        ("unknown", None),
    ],
)
def test_map_plural_article_to_int(value: str, expected: int | None) -> None:
    assert map_plural_article_to_int(value) == expected


# ---------------------------------------------------------------------------
# map_word_type
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value, expected",
    [
        ("Nomen", "Nomen"),
        ("NOMEN", "Nomen"),
        (" verb ", "Verb"),
        ("", ""),
        ("unknown", ""),
        ("noun", ""),  # English label isn't a stored value, unlike Nomen
    ],
)
def test_map_word_type(value: str, expected: str) -> None:
    assert map_word_type(value) == expected


# ---------------------------------------------------------------------------
# parse_row
# ---------------------------------------------------------------------------


def _make_row(**overrides: str) -> dict[str, str]:
    row = {"Einheit": "Werkzeug", "Vokabel": "Hammer", "Artikel": "der"}
    row.update(overrides)
    return row


def test_parse_row_returns_parsed_row() -> None:
    result = parse_row(_make_row(), 1)
    assert isinstance(result, ParsedRow)
    assert result.unit == "Werkzeug"
    assert result.word == "Hammer"
    assert result.article == "der"


def test_parse_row_parses_plural_article() -> None:
    result = parse_row(_make_row(**{"Pluralartikel": "die (Plural)"}), 1)
    assert isinstance(result, ParsedRow)
    assert result.plural_article == "die (Plural)"


def test_parse_row_parses_example_sentence() -> None:
    result = parse_row(_make_row(Beispielsatz="Der Hammer ist schwer."), 1)
    assert isinstance(result, ParsedRow)
    assert result.example == "Der Hammer ist schwer."


def test_parse_row_parses_word_type() -> None:
    result = parse_row(_make_row(Wortart="Nomen"), 1)
    assert isinstance(result, ParsedRow)
    assert result.word_type == "Nomen"


def test_parse_row_english_column_names() -> None:
    row = {
        "Units": "Werkzeug",
        "Word": "Hammer",
        "Singular Article": "der",
        "Plural Article": "die (Plural)",
        "Example sentence": "Der Hammer ist schwer.",
    }
    result = parse_row(row, 1)
    assert isinstance(result, ParsedRow)
    assert result.unit == "Werkzeug"
    assert result.word == "Hammer"
    assert result.article == "der"
    assert result.plural_article == "die (Plural)"
    assert result.example == "Der Hammer ist schwer."


def test_parse_row_missing_unit_returns_error() -> None:
    result = parse_row(_make_row(Einheit=""), 1)
    assert isinstance(result, RowResult)
    assert result.error is not None


def test_parse_row_missing_word_returns_error() -> None:
    result = parse_row(_make_row(Vokabel=""), 1)
    assert isinstance(result, RowResult)
    assert result.error is not None


def test_parse_row_no_recognised_columns_returns_error() -> None:
    result = parse_row({"Unknown": "value"}, 1)
    assert isinstance(result, RowResult)
    assert result.error is not None


def test_parse_row_strips_whitespace_from_column_names() -> None:
    row = {" Einheit ": "Werkzeug", " Vokabel ": "Hammer", " Artikel ": "der"}
    result = parse_row(row, 1)
    assert isinstance(result, ParsedRow)


def test_parse_row_does_not_report_recognised_columns_as_unexpected(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Recognised headers are matched case-insensitively, so no row logs them
    as unexpected columns."""
    row = {"einheit": "Werkzeug", "VOKABEL": "Hammer", "Artikel": "der"}
    with caplog.at_level(logging.INFO):
        parse_row(row, 1)
    assert "unexpected columns" not in caplog.text


# ---------------------------------------------------------------------------
# import_words_from_csv — integration
# ---------------------------------------------------------------------------


def _make_dataset(headers: list[str], rows: list[list[Any]]) -> Dataset:
    ds = Dataset(headers=headers)
    for row in rows:
        ds.append(row)
    return ds


@pytest.fixture
def job(db: None) -> Job:
    return Job.objects.create(name="Test Job")


@pytest.fixture
def user(db: None) -> User:
    return get_user_model().objects.create_superuser(
        username="importer", email="importer@example.com", password="password"
    )


def _job_words(job: Job) -> QuerySet[Word]:
    """
    Return queryset of words imported into the given job. ``distinct()`` is
    required because a word linked to more than one unit of the same job
    would otherwise join into more than one row.
    """
    return Word.objects.filter(units__jobs=job).distinct()


@pytest.mark.django_db
def test_import_with_german_headers(job: Job, user: User) -> None:
    ds = _make_dataset(
        ["Einheit", "Vokabel", "Artikel"],
        [["Werkzeug", "Hammer", "der"], ["Werkzeug", "Säge", "die"]],
    )
    errors = import_words_from_csv(ds, job, user).errors
    assert errors == []
    assert _job_words(job).count() == 2


@pytest.mark.django_db
def test_import_puts_units_and_words_into_the_area_of_the_job(user: User) -> None:
    """The units and words of a job belong to the area of that job (#1061)."""
    area = Area.objects.create(name="Kolping")
    job = Job.objects.create(name="Area job", area=area)
    ds = _make_dataset(
        ["Einheit", "Vokabel", "Artikel"], [["Werkzeug", "Hammer", "der"]]
    )

    errors = import_words_from_csv(ds, job, user).errors

    assert errors == []
    assert _job_words(job).get(word="Hammer").area == area
    assert Unit.objects.get(title="Werkzeug", jobs=job).area == area


@pytest.mark.django_db
def test_reimport_with_english_headers(job: Job, user: User) -> None:
    """Re-import of a CSV exported with English admin locale works (issue #775)."""
    ds = _make_dataset(
        ["Units", "Word", "Singular Article", "Plural Article", "Example sentence"],
        [["Werkzeug", "Hammer", "der", "die (Plural)", "Der Hammer ist schwer."]],
    )
    errors = import_words_from_csv(ds, job, user).errors
    assert errors == []
    word = _job_words(job).get(word="Hammer")
    assert word.plural_article == 1
    assert word.example_sentence == "Der Hammer ist schwer."


@pytest.mark.django_db
def test_imported_word_with_example_sentence_is_not_checked(
    job: Job, user: User
) -> None:
    """Issue #917: a word imported with an example sentence must not appear
    pre-confirmed — its example_sentence_check_status must persist as
    NOT_CHECKED, matching the default a manually created word gets."""
    ds = _make_dataset(
        ["Units", "Word", "Singular Article", "Example sentence"],
        [["Werkzeug", "Hammer", "der", "Der Hammer ist schwer."]],
    )
    errors = import_words_from_csv(ds, job, user).errors
    assert errors == []
    word = _job_words(job).get(word="Hammer")
    assert word.example_sentence == "Der Hammer ist schwer."
    assert word.example_sentence_check_status == "NOT_CHECKED"
    assert word.audio_check_status == "NOT_CHECKED"
    assert word.image_check_status == "NOT_CHECKED"


@pytest.mark.django_db
def test_reimport_with_german_headers(job: Job, user: User) -> None:
    """Re-import of a CSV exported with German admin locale works (issue #775)."""
    ds = _make_dataset(
        ["Einheit", "Vokabel", "Singularartikel", "Pluralartikel", "Beispielsatz"],
        [["Werkzeug", "Hammer", "der", "die (Plural)", "Der Hammer ist schwer."]],
    )
    errors = import_words_from_csv(ds, job, user).errors
    assert errors == []
    assert _job_words(job).get(word="Hammer").plural_article == 1


@pytest.mark.django_db
def test_import_plural_word(job: Job, user: User) -> None:
    """The Plural column is imported and stored on the word."""
    ds = _make_dataset(
        ["Units", "Word", "Singular Article", "Plural", "Plural Article"],
        [["Werkzeug", "Hammer", "der", "Hämmer", "die"]],
    )
    errors = import_words_from_csv(ds, job, user).errors
    assert errors == []
    word = _job_words(job).get(word="Hammer")
    assert word.plural == "Hämmer"
    assert word.plural_article == 1


@pytest.mark.django_db
def test_plural_article_short_form_stored(job: Job, user: User) -> None:
    """'die' (short form exported by the exporter) is stored as plural article 1."""
    ds = _make_dataset(
        ["Units", "Word", "Singular Article", "Plural Article"],
        [["Werkzeug", "Hammer", "der", "die"]],
    )
    import_words_from_csv(ds, job, user)
    assert _job_words(job).get(word="Hammer").plural_article == 1


@pytest.mark.django_db
def test_plural_article_dash_stored_as_none(job: Job, user: User) -> None:
    """'-' in the plural article column (exporter default) is stored as None."""
    ds = _make_dataset(
        ["Units", "Word", "Singular Article", "Plural Article"],
        [["Werkzeug", "Hammer", "der", "-"]],
    )
    import_words_from_csv(ds, job, user)
    assert _job_words(job).get(word="Hammer").plural_article is None


@pytest.mark.django_db
def test_extra_export_columns_are_ignored(job: Job, user: User) -> None:
    """Has audio? and Creation date are export-only metadata columns with no
    matching field to import into — they must not cause errors."""
    ds = _make_dataset(
        ["Units", "Word", "Singular Article", "Has audio?", "Creation date"],
        [["Werkzeug", "Hammer", "der", "No", "01.01.2026 10:00"]],
    )
    errors = import_words_from_csv(ds, job, user).errors
    assert errors == []
    assert _job_words(job).count() == 1


@pytest.mark.django_db
def test_word_type_column_is_imported(job: Job, user: User) -> None:
    """Word type — previously silently dropped on re-import — is now stored."""
    ds = _make_dataset(
        ["Units", "Word", "Singular Article", "Word type"],
        [["Werkzeug", "Hammer", "der", "Nomen"]],
    )
    errors = import_words_from_csv(ds, job, user).errors
    assert errors == []
    assert _job_words(job).get(word="Hammer").word_type == "Nomen"


@pytest.mark.django_db
def test_unrecognised_word_type_defaults_to_empty(job: Job, user: User) -> None:
    """An unrecognised word type value doesn't fail the row, just falls back
    to the model default instead of being stored verbatim."""
    ds = _make_dataset(
        ["Units", "Word", "Singular Article", "Word type"],
        [["Werkzeug", "Hammer", "der", "not-a-real-type"]],
    )
    errors = import_words_from_csv(ds, job, user).errors
    assert errors == []
    assert _job_words(job).get(word="Hammer").word_type == ""


@pytest.mark.django_db
def test_empty_rows_produce_errors(job: Job, user: User) -> None:
    ds = _make_dataset(
        ["Einheit", "Vokabel", "Artikel"],
        [["", "Hammer", "der"], ["Werkzeug", "", "der"]],
    )
    errors = import_words_from_csv(ds, job, user).errors
    assert len(errors) == 2
    assert _job_words(job).count() == 0


@pytest.mark.django_db
def test_error_messages_name_the_row_the_file_shows(job: Job, user: User) -> None:
    """The headers occupy row 1, so the second data row is row 3 — the number
    the editor sees next to it in their spreadsheet."""
    ds = _make_dataset(
        ["Einheit", "Vokabel", "Artikel"],
        [["Werkzeug", "Hammer", "der"], ["Werkzeug", "", "die"]],
    )

    errors = import_words_from_csv(ds, job, user).errors

    assert len(errors) == 1
    assert "Row 3" in str(errors[0])


@pytest.mark.django_db
def test_imported_words_and_units_are_attributed_to_the_importing_user(
    job: Job, user: User
) -> None:
    """Units and words created by a CSV import record who created them, not just their group."""
    ds = _make_dataset(
        ["Einheit", "Vokabel", "Artikel"],
        [["Werkzeug", "Hammer", "der"]],
    )
    import_words_from_csv(ds, job, user)

    word = _job_words(job).get(word="Hammer")
    unit = word.units.get()
    assert word.created_by_user == user
    assert word.creator_is_admin is True
    assert unit.created_by_user == user
    assert unit.creator_is_admin is True


@pytest.mark.django_db
def test_imported_words_are_attributed_to_the_importing_users_group(job: Job) -> None:
    """Units and words created by a CSV import inherit the importing user's group."""
    group = Group.objects.create(name="Importers")
    non_admin_user = get_user_model().objects.create_user(
        username="non_admin_importer", password="password"
    )
    non_admin_user.groups.add(group)

    ds = _make_dataset(
        ["Einheit", "Vokabel", "Artikel"],
        [["Werkzeug", "Hammer", "der"]],
    )
    import_words_from_csv(ds, job, non_admin_user)

    word = _job_words(job).get(word="Hammer")
    assert word.created_by == group
    assert word.creator_is_admin is False


@pytest.mark.django_db
def test_import_raises_if_user_has_no_group_and_is_not_superuser(
    job: Job,
) -> None:
    """A non-admin user without a group cannot own the imported content."""
    orphan_user = get_user_model().objects.create_user(
        username="orphan", password="password"
    )
    ds = _make_dataset(
        ["Einheit", "Vokabel", "Artikel"],
        [["Werkzeug", "Hammer", "der"]],
    )
    with pytest.raises(IndexError):
        import_words_from_csv(ds, job, orphan_user)


# ---------------------------------------------------------------------------
# pronunciation column
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("header", ["Aussprache", "Pronunciation"])
def test_parse_row_reads_the_pronunciation_column(header: str) -> None:
    row = {
        "Einheit": "Backwaren",
        "Vokabel": "Baiser",
        "Artikel": "das",
        header: "Bessee",
    }

    result = parse_row(row, 1)

    assert isinstance(result, ParsedRow)
    assert result.pronunciation == "Bessee"


def test_parse_row_defaults_pronunciation_to_empty() -> None:
    row = {"Einheit": "Werkzeug", "Vokabel": "Hammer", "Artikel": "der"}

    result = parse_row(row, 1)

    assert isinstance(result, ParsedRow)
    assert result.pronunciation == ""


@pytest.mark.django_db
def test_import_stores_pronunciation_on_the_word(job: Job, user: User) -> None:
    ds = _make_dataset(
        ["Einheit", "Vokabel", "Artikel", "Aussprache"],
        [["Backwaren", "Baiser", "das", "Bessee"], ["Werkzeug", "Hammer", "der", ""]],
    )

    errors = import_words_from_csv(ds, job, user).errors

    assert errors == []
    assert _job_words(job).get(word="Baiser").pronunciation == "Bessee"
    assert _job_words(job).get(word="Hammer").pronunciation == ""


# ---------------------------------------------------------------------------
# Multi-unit words ("Units" column joined with " | ", see issue #738)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_pipe_separated_units_are_split_and_both_linked(job: Job, user: User) -> None:
    """A word exported from two units of the same job (joined with " | " by
    ``WordExportResource.dehydrate_units``) must re-import into *both* of
    those units, not into one new unit literally named "A | B"."""
    ds = _make_dataset(
        ["Einheit", "Vokabel", "Artikel"],
        [["Werkzeuge | Baustelle", "Hammer", "der"]],
    )
    summary = import_words_from_csv(ds, job, user)
    assert summary.errors == []
    word = _job_words(job).get(word="Hammer")
    assert set(word.units.values_list("title", flat=True)) == {
        "Werkzeuge",
        "Baustelle",
    }
    assert summary.units_created == 2


@pytest.mark.django_db
def test_pipe_separated_units_tolerate_missing_spaces(job: Job, user: User) -> None:
    """The split is lenient about whitespace around the "|" separator, not
    just the exact " | " the exporter happens to produce."""
    ds = _make_dataset(
        ["Einheit", "Vokabel", "Artikel"],
        [["Werkzeuge|Baustelle", "Hammer", "der"]],
    )
    import_words_from_csv(ds, job, user)
    word = _job_words(job).get(word="Hammer")
    assert set(word.units.values_list("title", flat=True)) == {
        "Werkzeuge",
        "Baustelle",
    }


@pytest.mark.django_db
def test_a_unit_named_twice_in_one_row_is_linked_once(job: Job, user: User) -> None:
    """The word's units are written directly, so a row repeating a title must
    not produce two identical (unit, word) rows."""
    ds = _make_dataset(
        ["Einheit", "Vokabel", "Artikel"],
        [["Werkzeuge | Werkzeuge", "Hammer", "der"]],
    )
    summary = import_words_from_csv(ds, job, user)
    assert summary.errors == []
    assert _job_words(job).get(word="Hammer").units.count() == 1


@pytest.mark.django_db
def test_pipe_separated_units_reuse_the_row_cache(job: Job, user: User) -> None:
    """Two rows naming the same multi-unit combination reuse the same two
    units instead of creating duplicates."""
    ds = _make_dataset(
        ["Einheit", "Vokabel", "Artikel"],
        [
            ["Werkzeuge | Baustelle", "Hammer", "der"],
            ["Werkzeuge | Baustelle", "Säge", "die"],
        ],
    )
    summary = import_words_from_csv(ds, job, user)
    assert summary.errors == []
    assert summary.units_created == 2
    hammer = _job_words(job).get(word="Hammer")
    saege = _job_words(job).get(word="Säge")
    assert set(hammer.units.values_list("pk", flat=True)) == set(
        saege.units.values_list("pk", flat=True)
    )


# ---------------------------------------------------------------------------
# Extending units the job already has
# ---------------------------------------------------------------------------


def _tool_dataset(word: str, article: str, unit: str = "Werkzeug") -> Dataset:
    return _make_dataset(["Einheit", "Vokabel", "Artikel"], [[unit, word, article]])


def _job_units(job: Job, title: str) -> QuerySet[Unit]:
    return Unit.objects.filter(jobs=job, title=title)


@pytest.mark.django_db
def test_second_import_extends_the_existing_unit(job: Job, user: User) -> None:
    """A follow-up CSV naming a unit the job already has adds its words to
    that unit instead of creating a second one with the same title."""
    import_words_from_csv(_tool_dataset("Hammer", "der"), job, user)

    summary = import_words_from_csv(_tool_dataset("Säge", "die"), job, user)

    assert summary.errors == []
    assert summary.units_created == 0
    assert summary.units_reused == 1
    unit = _job_units(job, "Werkzeug").get()
    assert set(unit.words.values_list("word", flat=True)) == {"Hammer", "Säge"}


@pytest.mark.django_db
def test_a_same_titled_unit_of_another_job_is_not_reused(job: Job, user: User) -> None:
    """A unit of the same title belonging to another job is left alone."""
    other_job = Job.objects.create(name="Other Job")
    import_words_from_csv(_tool_dataset("Hammer", "der"), other_job, user)

    summary = import_words_from_csv(_tool_dataset("Säge", "die"), job, user)

    assert summary.units_created == 1
    assert summary.units_reused == 0
    assert _job_units(other_job, "Werkzeug").get().words.get().word == "Hammer"


@pytest.mark.django_db
def test_pipe_separated_units_mix_existing_and_new(job: Job, user: User) -> None:
    """One row may name both a unit the job already has and one it doesn't."""
    import_words_from_csv(_tool_dataset("Hammer", "der"), job, user)

    ds = _make_dataset(
        ["Einheit", "Vokabel", "Artikel"],
        [["Werkzeug | Baustelle", "Säge", "die"]],
    )
    summary = import_words_from_csv(ds, job, user)

    assert summary.units_created == 1
    assert summary.units_reused == 1
    saege = _job_words(job).get(word="Säge")
    assert set(saege.units.values_list("title", flat=True)) == {
        "Werkzeug",
        "Baustelle",
    }
    assert _job_units(job, "Werkzeug").count() == 1


@pytest.mark.django_db
def test_the_oldest_of_several_same_titled_units_is_extended(
    job: Job, user: User
) -> None:
    """Imports made before this behaviour existed can leave a job with
    several same-titled units; every later import converges on the first."""
    oldest = Unit.objects.create(title="Werkzeug")
    oldest.jobs.add(job)
    duplicate = Unit.objects.create(title="Werkzeug")
    duplicate.jobs.add(job)

    import_words_from_csv(_tool_dataset("Hammer", "der"), job, user)

    assert oldest.words.get().word == "Hammer"
    assert not duplicate.words.exists()


@pytest.mark.django_db
def test_extending_a_unit_leaves_its_own_attributes_alone(job: Job, user: User) -> None:
    """Adding words to an existing unit must not re-attribute it to the
    importing user or link it to its job a second time."""
    owner = get_user_model().objects.create_superuser(
        username="owner", email="owner@example.com", password="password"
    )
    import_words_from_csv(_tool_dataset("Hammer", "der"), job, owner)

    import_words_from_csv(_tool_dataset("Säge", "die"), job, user)

    unit = _job_units(job, "Werkzeug").get()
    assert unit.created_by_user == owner
    assert unit.jobs.count() == 1


# ---------------------------------------------------------------------------
# Alternative words
# ---------------------------------------------------------------------------


def test_parse_alternative_words_sorts_by_number() -> None:
    row = _make_row(
        **{
            "Alternative word 2": "Fäustel",
            "Alternative singular article 2": "der",
            "alternative word 1": " Schlegel ",
            "ALTERNATIVE SINGULAR ARTICLE 1": "Der",
        }
    )

    alternative_words, invalid_count = parse_alternative_words(row)

    assert [word.word for word in alternative_words] == ["Schlegel", "Fäustel"]
    assert [word.singular_article for word in alternative_words] == [
        SingularArticle.DER,
        SingularArticle.DER,
    ]
    assert invalid_count == 0


@pytest.mark.parametrize(
    "word_header, article_header",
    [
        ("Alternative word 1", "Alternative singular article 1"),
        ("Alternatives Wort 1", "Alternativer Singularartikel 1"),
    ],
)
def test_parse_alternative_words_recognises_english_and_german_headers(
    word_header: str, article_header: str
) -> None:
    row = _make_row(**{word_header: "Schlegel", article_header: "der"})

    alternative_words, invalid_count = parse_alternative_words(row)

    assert [word.word for word in alternative_words] == ["Schlegel"]
    assert [word.singular_article for word in alternative_words] == [
        SingularArticle.DER
    ]
    assert invalid_count == 0


@pytest.mark.parametrize(
    "header", ["Alternative word", "Alternatives Wort", "Alternative singular article"]
)
def test_parse_alternative_words_ignores_headers_without_number(header: str) -> None:
    assert parse_alternative_words(_make_row(**{header: "Schlegel"})) == ((), 0)


def test_parse_alternative_words_ignores_empty_slots() -> None:
    row = _make_row(**{"Alternative word 1": "", "Alternative singular article 1": " "})

    assert parse_alternative_words(row) == ((), 0)


def test_parse_alternative_words_counts_words_without_word_as_invalid() -> None:
    row = _make_row(
        **{"Alternative word 1": "", "Alternative singular article 1": "der"}
    )

    assert parse_alternative_words(row) == ((), 1)


@pytest.mark.parametrize("article", ["", "dem"])
def test_parse_alternative_words_maps_missing_or_unknown_article_to_none(
    article: str,
) -> None:
    """Like for the main word, the article is optional."""
    row = _make_row(
        **{"Alternative word 1": "Schlegel", "Alternative singular article 1": article}
    )

    alternative_words, invalid_count = parse_alternative_words(row)

    assert [word.singular_article for word in alternative_words] == [
        SingularArticle.NONE
    ]
    assert invalid_count == 0


def test_parse_row_does_not_report_alternative_word_columns_as_unexpected(
    caplog: pytest.LogCaptureFixture,
) -> None:
    row = _make_row(
        **{"Alternative word 1": "Schlegel", "Alternative singular article 1": "der"}
    )
    with caplog.at_level(logging.INFO):
        result = parse_row(row, 1)

    assert isinstance(result, ParsedRow)
    assert len(result.alternative_words) == 1
    assert "unexpected columns" not in caplog.text


@pytest.mark.django_db
def test_import_stores_alternative_words(job: Job, user: User) -> None:
    ds = _make_dataset(
        [
            "Einheit",
            "Vokabel",
            "Artikel",
            "Alternative word 1",
            "Alternative singular article 1",
        ],
        [["Werkzeug", "Hammer", "der", "Schlegel", "der"]],
    )

    errors = import_words_from_csv(ds, job, user).errors

    assert errors == []
    alternative_word = AlternativeWord.objects.get(
        word=_job_words(job).get(word="Hammer")
    )
    assert alternative_word.alt_word == "Schlegel"
    assert alternative_word.singular_article == SingularArticle.DER


@pytest.mark.django_db
def test_import_reports_the_number_of_invalid_alternative_words(
    job: Job, user: User
) -> None:
    """Invalid alternative words are skipped and counted in a single error,
    while their words and valid alternative words are still imported."""
    ds = _make_dataset(
        [
            "Einheit",
            "Vokabel",
            "Artikel",
            "Alternative word 1",
            "Alternative singular article 1",
            "Alternative word 2",
            "Alternative singular article 2",
        ],
        [
            ["Werkzeug", "Hammer", "der", "Schlegel", "der", "", "das"],
            ["Werkzeug", "Säge", "die", "", "die", "", ""],
        ],
    )

    summary = import_words_from_csv(ds, job, user)

    assert summary.errors == [
        "2 alternative words could not be imported due to errors."
    ]
    assert summary.words_created == 2
    assert list(AlternativeWord.objects.values_list("alt_word", flat=True)) == [
        "Schlegel"
    ]

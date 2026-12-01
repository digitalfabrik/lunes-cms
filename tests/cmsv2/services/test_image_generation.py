"""
Tests for the background image generation worker.
"""

from __future__ import annotations

import base64
import threading
from collections.abc import Generator
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from django.core.files.base import ContentFile
from pytest_django import Settings

from lunes_cms.cmsv2.models import (
    Area,
    ImagePrompt,
    Job,
    Unit,
    UnitWordRelation,
    Word,
)
from lunes_cms.cmsv2.models import word as word_module
from lunes_cms.cmsv2.models.static import ImageSource
from lunes_cms.cmsv2.services import image_generation, show_people
from lunes_cms.cmsv2.services.ai_label import LABEL_PATH, LABEL_WIDTH_RATIO
from lunes_cms.cmsv2.utils import OpenAIConfigurationError


@pytest.fixture(autouse=True)
def _bypass_webp_conversion() -> Generator[None, None, None]:
    """
    Word.save() runs ``convert_image_to_webp()`` (Pillow re-encodes the file)
    when an image is set. We feed dummy bytes through the worker, so skip the
    conversion step in tests.
    """
    with mock.patch.object(
        word_module, "convert_image_to_webp", lambda image_field: False
    ):
        yield


@pytest.fixture
def fast_worker(
    transactional_db: None, settings: Settings, tmp_path: Path
) -> Generator[None, None, None]:
    """
    Strip the throttle so tests don't sleep, start from an empty Word table,
    and write media to an isolated temp dir.

    The worker scans the *whole* Word table. The session-scoped ``test_data``
    fixture plus ``transaction=True`` (no rollback between tests) can leave rows
    around, so wipe them first to keep these tests isolated. A per-test
    ``MEDIA_ROOT`` keeps generated files isolated across runs. ``transaction=True``
    also flushes tables Django only ever seeds through a migration, so the main
    app area a new ``Job`` defaults to is restored here too (#1016).
    """
    settings.MEDIA_ROOT = str(tmp_path)
    Word.objects.all().delete()
    Area.objects.get_or_create(is_main_app=True, defaults={"name": "Lunes"})
    with mock.patch.object(image_generation, "time") as mocked_time:
        mocked_time.sleep = lambda _seconds: None
        yield


def _run_drain(word_ids: list[int] | None = None, **kwargs: Any) -> None:
    """
    Run the worker in a thread, like it runs in production.

    ``drain_pending_images`` calls ``connection.close()`` on exit (it returns
    the DB connection of its worker thread); calling it inline would close the
    *test's* connection. All worker tests are ``transaction=True`` so the
    worker thread sees committed data.
    """
    thread = threading.Thread(
        target=image_generation.drain_pending_images,
        kwargs={"word_ids": word_ids, "throttle_seconds": 0, **kwargs},
    )
    thread.start()
    thread.join(timeout=10)
    assert not thread.is_alive()


def _make_word(**overrides: Any) -> Word:
    defaults: dict[str, Any] = {
        "word": "Hammer",
        "singular_article": 1,
    }
    defaults.update(overrides)
    return Word.objects.create(**defaults)


@pytest.mark.django_db(transaction=True)
def test_drain_generates_image_for_word_missing_image(fast_worker: None) -> None:
    word = _make_word(word="Hammer")

    with mock.patch.object(
        image_generation, "openai_image_bytes", return_value=b"fake-png"
    ) as image_call:
        _run_drain()

    word.refresh_from_db()
    assert word.image
    assert word.image.read() == b"fake-png"
    assert word.image_source == ImageSource.AI_LABELED
    assert image_call.call_count == 1
    assert ImagePrompt.get_default().is_used


@pytest.mark.django_db(transaction=True)
def test_drain_records_the_prompt_and_model_of_the_image(
    fast_worker: None, settings: Settings
) -> None:
    settings.OPENAI_IMAGE_MODELS = ["image-model"]
    word = _make_word(word="Hammer")

    with mock.patch.object(image_generation, "openai_image_bytes", return_value=b"x"):
        _run_drain()

    word.refresh_from_db()
    assert word.image_prompt == ImagePrompt.get_default()
    assert word.image_model == "image-model"


@pytest.mark.django_db(transaction=True)
def test_drain_uses_the_selected_prompt_and_model(
    fast_worker: None, settings: Settings
) -> None:
    settings.OPENAI_IMAGE_MODELS = ["model-a", "model-b"]
    selected = ImagePrompt.objects.create(name="Gewählt", prompt="GEWÄHLT {{ word }}")
    word = _make_word(word="Hammer")

    with mock.patch.object(
        image_generation, "openai_image_bytes", return_value=b"x"
    ) as image_call:
        _run_drain(image_prompt=selected, model="model-b")

    prompt, _area, model = image_call.call_args.args
    assert prompt.startswith("GEWÄHLT Hammer")
    assert model == "model-b"
    word.refresh_from_db()
    assert word.image_prompt == selected
    assert word.image_model == "model-b"
    selected.refresh_from_db()
    assert selected.is_used


@pytest.mark.django_db(transaction=True)
def test_drain_defaults_to_the_first_model(
    fast_worker: None, settings: Settings
) -> None:
    settings.OPENAI_IMAGE_MODELS = ["model-a", "model-b"]
    _make_word(word="Hammer")

    with mock.patch.object(
        image_generation, "openai_image_bytes", return_value=b"x"
    ) as image_call:
        _run_drain()

    assert image_call.call_args.args[2] == "model-a"


@pytest.mark.django_db(transaction=True)
def test_drain_classifies_the_word_for_a_show_people_prompt(
    fast_worker: None,
) -> None:
    ImagePrompt.objects.create(
        name="Mit Personen",
        supports_show_people=True,
        prompt_with_people="MIT {{ word }}",
        prompt_without_people="OHNE {{ word }}",
        is_default=True,
    )
    word = _make_word(word="Beratung")

    with (
        mock.patch.object(
            show_people, "classify_show_people", return_value=True
        ) as classify,
        mock.patch.object(
            image_generation, "openai_image_bytes", return_value=b"x"
        ) as image_call,
    ):
        _run_drain()

    assert classify.call_count == 1
    assert image_call.call_args.args[0].startswith("MIT Beratung")
    word.refresh_from_db()
    assert word.show_people is True


@pytest.mark.django_db(transaction=True)
def test_drain_leaves_the_prompt_unused_if_generation_fails(
    fast_worker: None,
) -> None:
    _make_word(word="Hammer")

    with mock.patch.object(
        image_generation, "openai_image_bytes", side_effect=ValueError("boom")
    ):
        _run_drain()

    assert not ImagePrompt.get_default().is_used


@pytest.mark.django_db(transaction=True)
def test_drain_stores_image_under_standard_path(fast_worker: None) -> None:
    word = _make_word(word="Säge & Co")

    with mock.patch.object(
        image_generation, "openai_image_bytes", return_value=b"fake-png"
    ):
        _run_drain()

    word.refresh_from_db()
    # Naming is delegated to the field's ``upload_to`` (a UUID under images/),
    # consistent with every other image in the system — never word-derived.
    assert word.image.name is not None
    assert word.image.name.startswith("images/")
    # The extension is OpenAI's output format, so Word.save() has nothing to
    # convert and the bytes stay the ones OpenAI signed.
    assert word.image.name.endswith(".webp")
    assert "Säge" not in word.image.name


@pytest.mark.django_db(transaction=True)
def test_drain_is_idempotent_for_already_generated_words(fast_worker: None) -> None:
    word = _make_word(word="Hammer")
    word.image.save("hammer.png", ContentFile(b"existing"))
    word.refresh_from_db()

    with mock.patch.object(image_generation, "openai_image_bytes") as image_call:
        _run_drain()

    assert image_call.call_count == 0


@pytest.mark.django_db(transaction=True)
def test_drain_isolates_failures_per_row(fast_worker: None) -> None:
    failing = _make_word(word="Schraubenzieher")
    succeeding = _make_word(word="Säge")

    def maybe_fail(prompt: str, _area: Area, _model: str) -> bytes:
        if "Schraubenzieher" in prompt:
            raise ValueError("simulated openai 5xx")
        return b"ok-png"

    with mock.patch.object(
        image_generation, "openai_image_bytes", side_effect=maybe_fail
    ):
        _run_drain()

    failing.refresh_from_db()
    succeeding.refresh_from_db()
    assert not failing.image
    assert succeeding.image.read() == b"ok-png"


@pytest.mark.django_db(transaction=True)
def test_drain_exits_quietly_when_openai_not_configured(fast_worker: None) -> None:
    _make_word(word="Hammer")

    with mock.patch.object(
        image_generation,
        "openai_image_bytes",
        side_effect=OpenAIConfigurationError("missing key"),
    ):
        # Should return without raising.
        _run_drain()


@pytest.mark.django_db(transaction=True)
def test_drain_skips_words_with_empty_word(fast_worker: None) -> None:
    Word.objects.create(word="", singular_article=0)

    with mock.patch.object(image_generation, "openai_image_bytes") as image_call:
        _run_drain()

    assert image_call.call_count == 0


@pytest.mark.django_db(transaction=True)
def test_drain_does_not_repick_a_failed_row(fast_worker: None) -> None:
    word = _make_word(word="Hammer")

    with mock.patch.object(
        image_generation,
        "openai_image_bytes",
        side_effect=ValueError("boom"),
    ) as image_call:
        _run_drain()

    word.refresh_from_db()
    assert not word.image
    # Tried exactly once this pass, then parked in failed_pks (no money-burning loop).
    assert image_call.call_count == 1


@pytest.mark.django_db(transaction=True)
def test_drain_only_processes_given_word_ids(fast_worker: None) -> None:
    imported = _make_word(word="Hammer")
    other = _make_word(word="Säge")

    with mock.patch.object(
        image_generation, "openai_image_bytes", return_value=b"png"
    ) as image_call:
        _run_drain(word_ids=[imported.pk])

    imported.refresh_from_db()
    other.refresh_from_db()
    assert imported.image.read() == b"png"
    assert not other.image
    assert image_call.call_count == 1


@pytest.mark.django_db(transaction=True)
def test_drain_is_single_flight(fast_worker: None) -> None:
    _make_word(word="Hammer")

    image_generation._drain_lock.acquire()  # pylint: disable=protected-access
    try:
        with mock.patch.object(image_generation, "openai_image_bytes") as image_call:
            # Lock already held -> should return immediately, doing nothing.
            _run_drain()
        assert image_call.call_count == 0
    finally:
        image_generation._drain_lock.release()  # pylint: disable=protected-access


def _fake_openai_client() -> mock.MagicMock:
    client = mock.MagicMock()
    client.images.edit.return_value.data = [
        mock.MagicMock(b64_json=base64.b64encode(b"webp-bytes").decode())
    ]
    return client


@pytest.mark.django_db
def test_build_image_prompt_includes_word_and_optional_hints() -> None:
    bare = image_generation.build_image_prompt("Hammer")
    # Quotes around the the word make it more likely to have the word printed in the image
    assert "Hammer" in bare
    assert '"Hammer"' not in bare
    assert "Lernmodul" not in bare

    enriched = image_generation.build_image_prompt(
        "Hammer",
        unit_title="Werkzeuge",
        additional_info="Profilansicht",
        job_title="Tischler/in",
    )
    assert "Werkzeuge" in enriched
    assert "Profilansicht" in enriched
    assert "Tischler/in" in enriched


def _legacy_build_image_prompt(
    word_text: str,
    unit_title: str | None = None,
    additional_info: str | None = None,
    job_title: str | None = None,
    allow_text_in_image: bool = False,
) -> str:
    """
    ``build_image_prompt`` as it was before the prompt moved into the
    database (#1143), to check the migrated default renders the same.
    """
    prompt = (
        f"Ein realistisches, professionelles Foto, das eindeutig zeigt: {word_text}."
    )
    if job_title:
        prompt += f" Berufsfeld (nur zur Einordnung, nicht abbilden): {job_title}."
    if unit_title:
        prompt += f" Thema (nur zur Einordnung, nicht abbilden): {unit_title}."
    prompt += (
        " Nur das zentrale Motiv ist zu sehen, vor einem neutralen weißen Hintergrund,"
        " ohne zusätzliche Objekte. Fotorealistisch, keine Illustration, kein Rendering."
    )
    prompt += (
        " Es sind keine Menschen, Gesichter oder Hände abgebildet, es sei denn, die"
        " Bedeutung des Wortes verlangt Menschen: wenn es eine Person, einen Körperteil"
        " oder eine Tätigkeit oder Situation bezeichnet, die ohne Menschen nicht"
        " darstellbar ist."
    )
    prompt += (
        " Wenn Personen zu sehen sind, zeige vielfältige Menschen: unterschiedlichen"
        " Geschlechts (auch nicht-binäre Personen), unterschiedlicher Hautfarbe und"
        " Herkunft (auch Schwarze Menschen und People of Color) und unterschiedlichen"
        " Alters, ohne Stereotype."
    )
    if additional_info:
        prompt += f" Hinweise zur Bildgestaltung: {additional_info}."
    if not allow_text_in_image:
        prompt += (
            " Außer der unten beschriebenen Kennzeichnung enthält das Bild keinerlei"
            " Text, Buchstaben, Zahlen, Beschriftungen, Untertitel oder Logos."
        )
    prompt += image_generation.AI_LABEL_PROMPT
    return prompt


@pytest.mark.django_db
@pytest.mark.parametrize("job_title", [None, "", "Tischler/in"])
@pytest.mark.parametrize("unit_title", [None, "", "Werkzeuge & Maschinen"])
@pytest.mark.parametrize("additional_info", [None, "", "Profilansicht <seitlich>"])
@pytest.mark.parametrize("allow_text_in_image", [False, True])
def test_the_migrated_default_prompt_renders_the_previous_prompt(
    job_title: str | None,
    unit_title: str | None,
    additional_info: str | None,
    allow_text_in_image: bool,
) -> None:
    kwargs: dict[str, Any] = {
        "unit_title": unit_title,
        "additional_info": additional_info,
        "job_title": job_title,
        "allow_text_in_image": allow_text_in_image,
    }

    assert image_generation.build_image_prompt(
        'Säge & "Hammer"', **kwargs
    ) == _legacy_build_image_prompt('Säge & "Hammer"', **kwargs)


@pytest.mark.django_db
def test_build_image_prompt_renders_the_given_prompt() -> None:
    other = ImagePrompt.objects.create(name="Skizze", prompt="Eine Skizze: {{ word }}.")

    prompt = image_generation.build_image_prompt("Hammer", image_prompt=other)

    assert prompt.startswith("Eine Skizze: Hammer.")
    assert prompt.endswith(image_generation.AI_LABEL_PROMPT)


@pytest.mark.django_db
def test_build_image_prompt_renders_the_default_prompt() -> None:
    ImagePrompt.objects.create(
        name="Skizze", prompt="Eine Skizze: {{ word }}.", is_default=True
    )

    assert image_generation.build_image_prompt("Hammer").startswith(
        "Eine Skizze: Hammer."
    )


@pytest.mark.django_db
def test_build_image_prompt_bans_text_by_default() -> None:
    prompt = image_generation.build_image_prompt("Rechnung")

    assert "keinerlei Text" in prompt


@pytest.mark.django_db
def test_build_image_prompt_always_requests_the_ai_label() -> None:
    """EU AI Act Art. 50 (issue #936): every generated image carries the label."""
    for prompt in (
        image_generation.build_image_prompt("Hammer"),
        image_generation.build_image_prompt("Rechnung", allow_text_in_image=True),
    ):
        assert "AI GENERATED" in prompt
        assert prompt.endswith(image_generation.AI_LABEL_PROMPT)


def test_the_label_prompt_names_the_label_width() -> None:
    assert (
        f"{round(LABEL_WIDTH_RATIO * 100)} Prozent" in image_generation.AI_LABEL_PROMPT
    )


@pytest.mark.django_db
def test_build_image_prompt_exempts_the_label_from_the_text_ban() -> None:
    """The ban and the label instruction would otherwise contradict each other."""
    prompt = image_generation.build_image_prompt("Rechnung")

    assert prompt.index("Kennzeichnung") < prompt.index("keinerlei Text")


def test_openai_image_bytes_requests_webp_from_openai(
    settings: Settings, main_app_area: Area
) -> None:
    """
    Asking OpenAI for the final format means we never re-encode, so its C2PA
    manifest and watermark survive into the stored file.
    """
    settings.OPENAI_IMAGE_OUTPUT_COMPRESSION = 85
    client = _fake_openai_client()

    with mock.patch.object(image_generation, "get_openai_client", return_value=client):
        assert image_generation.openai_image_bytes(
            "prompt", main_app_area, "image-model"
        ) == (b"webp-bytes")

    kwargs = client.images.edit.call_args.kwargs
    assert kwargs["output_format"] == "webp"
    assert kwargs["output_compression"] == 85


def test_openai_image_bytes_passes_the_label_as_reference_image(
    main_app_area: Area,
) -> None:
    client = _fake_openai_client()

    with mock.patch.object(image_generation, "get_openai_client", return_value=client):
        image_generation.openai_image_bytes("prompt", main_app_area, "image-model")

    filename, content, content_type = client.images.edit.call_args.kwargs["image"]
    assert filename == LABEL_PATH.name
    assert content == LABEL_PATH.read_bytes()
    assert content_type == "image/png"
    assert "input_fidelity" not in client.images.edit.call_args.kwargs


def test_generated_image_extension_matches_the_generated_format() -> None:
    """The stored suffix has to describe the bytes, or `Word.save()` re-encodes."""
    assert image_generation.GENERATED_IMAGE_FORMAT == "webp"
    assert image_generation.GENERATED_IMAGE_EXTENSION == ".webp"


@pytest.mark.django_db
def test_build_image_prompt_allows_text_when_requested() -> None:
    """Issue #918: items like a receipt need text/numbers to look right."""
    prompt = image_generation.build_image_prompt("Rechnung", allow_text_in_image=True)

    assert "keinerlei Text" not in prompt
    assert "Rechnung" in prompt


@pytest.mark.django_db(transaction=True)
def test_drain_passes_the_import_job_and_its_unit_to_the_prompt(
    fast_worker: None,
) -> None:
    imported = _make_word(word="Hammer")
    job = Job.objects.create(name="Tischler/in")
    unit = Unit.objects.create(title="Werkzeuge")
    unit.jobs.add(job)
    UnitWordRelation.objects.create(unit=unit, word=imported)

    with mock.patch.object(
        image_generation, "openai_image_bytes", return_value=b"png"
    ) as image_call:
        thread = threading.Thread(
            target=image_generation.drain_pending_images,
            kwargs={"word_ids": [imported.pk], "throttle_seconds": 0, "job": job},
        )
        thread.start()
        thread.join(timeout=10)
        assert not thread.is_alive()

    prompt = image_call.call_args.args[0]
    assert "(nur zur Einordnung, nicht abbilden): Tischler/in." in prompt
    assert "(nur zur Einordnung, nicht abbilden): Werkzeuge." in prompt


def _word_in_units(*units: tuple[str, list[str]]) -> Word:
    """
    Create a word in the given units, each given as its title and job names.
    """
    word = _make_word(word="Schlüssel")
    for title, job_names in units:
        unit = Unit.objects.create(title=title)
        for name in job_names:
            unit.jobs.add(Job.objects.get_or_create(name=name)[0])
        UnitWordRelation.objects.create(unit=unit, word=word)
    return word


@pytest.mark.django_db
def test_context_uses_the_only_unit_and_its_only_job() -> None:
    word = _word_in_units(("Werkzeuge", ["Tischler/in"]))

    context = image_generation.image_prompt_context(word)

    assert context == image_generation.ImagePromptContext(
        word="Schlüssel", unit_title="Werkzeuge", job_title="Tischler/in"
    )


@pytest.mark.django_db
def test_context_is_empty_for_a_word_without_units() -> None:
    context = image_generation.image_prompt_context(_make_word(word="Schlüssel"))

    assert context.unit_title is None
    assert context.job_title is None


@pytest.mark.django_db
def test_context_keeps_a_job_shared_by_several_units() -> None:
    word = _word_in_units(
        ("Werkzeuge", ["Tischler/in"]), ("Schließanlagen", ["Tischler/in"])
    )

    context = image_generation.image_prompt_context(word)

    assert context.unit_title is None
    assert context.job_title == "Tischler/in"


@pytest.mark.django_db
def test_context_leaves_out_several_jobs_instead_of_listing_them() -> None:
    word = _word_in_units(("Schlösser", ["Tischler/in", "Hausmeister/in"]))

    context = image_generation.image_prompt_context(word)

    assert context.unit_title == "Schlösser"
    assert context.job_title is None


@pytest.mark.django_db
def test_context_prefers_the_given_unit() -> None:
    word = _word_in_units(
        ("Werkzeuge", ["Tischler/in"]), ("Schließanlagen", ["Hausmeister/in"])
    )
    unit = Unit.objects.get(title="Schließanlagen")

    context = image_generation.image_prompt_context(word, unit=unit)

    assert context.unit_title == "Schließanlagen"
    assert context.job_title == "Hausmeister/in"


@pytest.mark.django_db
def test_context_picks_the_unit_within_the_given_job() -> None:
    word = _word_in_units(
        ("Werkzeuge", ["Tischler/in"]), ("Schließanlagen", ["Hausmeister/in"])
    )
    job = Job.objects.get(name="Tischler/in")

    context = image_generation.image_prompt_context(word, job=job)

    assert context.unit_title == "Werkzeuge"
    assert context.job_title == "Tischler/in"


@pytest.mark.django_db
def test_build_word_image_prompt_includes_the_resolved_context() -> None:
    word = _word_in_units(("Werkzeuge", ["Tischler/in"]))

    prompt = image_generation.build_word_image_prompt(
        word, additional_info="aus Metall"
    )

    assert prompt == image_generation.build_image_prompt(
        "Schlüssel",
        unit_title="Werkzeuge",
        additional_info="aus Metall",
        job_title="Tischler/in",
    )


def test_openai_image_bytes_requests_the_given_model(main_app_area: Area) -> None:
    client = _fake_openai_client()

    with mock.patch.object(image_generation, "get_openai_client", return_value=client):
        image_generation.openai_image_bytes("prompt", main_app_area, "model-b")

    assert client.images.edit.call_args.kwargs["model"] == "model-b"


def test_image_model_or_default(settings: Settings) -> None:
    settings.OPENAI_IMAGE_MODELS = ["model-a", "model-b"]

    assert image_generation.image_model_or_default(None) == "model-a"
    assert image_generation.image_model_or_default("") == "model-a"
    assert image_generation.image_model_or_default("model-b") == "model-b"
    with pytest.raises(ValueError):
        image_generation.image_model_or_default("unknown-model")

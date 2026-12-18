"""
Tests that the admin upload views validate a file before storing it (#1190).
"""

from __future__ import annotations

import io
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db.models import Model
from django.test.client import Client
from django.urls import reverse
from PIL import Image
from pytest_django import Settings

from lunes_cms.cmsv2.models import Job, Unit, Word
from lunes_cms.cmsv2.models.unit import UnitWordRelation

pytestmark = pytest.mark.django_db

#: One byte more than the 5 MB the upload validators allow
TOO_LARGE = 5 * 1024 * 1024 + 1


@pytest.fixture(name="media_root", autouse=True)
def fixture_media_root(settings: Settings, tmp_path: Path) -> Path:
    """Isolate stored files, so a test can check that nothing was written."""
    settings.MEDIA_ROOT = str(tmp_path)
    return tmp_path


def _word() -> Word:
    return Word.objects.create(
        word="Hammer", singular_article=1, example_sentence="Der Hammer ist schwer."
    )


def _unitword() -> UnitWordRelation:
    return UnitWordRelation.objects.create(
        unit=Unit.objects.create(title="Werkzeug"), word=_word()
    )


@dataclass(frozen=True)
class Endpoint:
    """An upload view, the object it changes and the field it stores into."""

    url_name: str
    create: Callable[[], Model]
    param: str
    field: str

    def post(self, client: Client, obj: Model, upload: SimpleUploadedFile) -> dict:
        response = client.post(
            reverse(f"cmsv2:{self.url_name}", args=[obj.pk]),
            {"action": "add", self.param: upload},
        )
        return {"status_code": response.status_code, **response.json()}


IMAGE_ENDPOINTS = [
    Endpoint(
        "update_job_icon", lambda: Job.objects.create(name="Bäcker"), "icon", "icon"
    ),
    Endpoint(
        "update_unit_icon", lambda: Unit.objects.create(title="Brot"), "icon", "icon"
    ),
    Endpoint("update_word_image", _word, "image", "image"),
    Endpoint("update_unitword_image", _unitword, "image", "image"),
]

AUDIO_ENDPOINTS = [
    Endpoint("update_word_audio", _word, "audio", "audio"),
    Endpoint(
        "update_word_example_sentence_audio",
        _word,
        "audio",
        "example_sentence_audio",
    ),
]


def _image_bytes(image_format: str) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (4, 4), "red").save(buf, format=image_format)
    return buf.getvalue()


def _stored_files(media_root: Path) -> list[Path]:
    return [path for path in media_root.rglob("*") if path.is_file()]


@pytest.mark.parametrize("endpoint", IMAGE_ENDPOINTS, ids=lambda e: e.url_name)
@pytest.mark.parametrize("image_format", ["PNG", "JPEG", "WEBP"])
def test_stores_allowed_image(
    admin_client: Client, endpoint: Endpoint, image_format: str
) -> None:
    obj = endpoint.create()
    upload = SimpleUploadedFile("picture.png", _image_bytes(image_format))

    result = endpoint.post(admin_client, obj, upload)

    assert result["status_code"] == 200, result
    obj.refresh_from_db()
    assert getattr(obj, endpoint.field)


@pytest.mark.parametrize("endpoint", IMAGE_ENDPOINTS, ids=lambda e: e.url_name)
def test_stores_image_under_the_extension_of_its_content(
    admin_client: Client, endpoint: Endpoint
) -> None:
    obj = endpoint.create()
    upload = SimpleUploadedFile("evil.html", _image_bytes("PNG"))

    result = endpoint.post(admin_client, obj, upload)

    assert result["status_code"] == 200, result
    obj.refresh_from_db()
    assert Path(getattr(obj, endpoint.field).name).suffix in (".png", ".webp")


@pytest.mark.parametrize("endpoint", IMAGE_ENDPOINTS, ids=lambda e: e.url_name)
@pytest.mark.parametrize(
    ("filename", "content"),
    [
        pytest.param("evil.html", b"<script>alert(1)</script>", id="html"),
        pytest.param("evil.png", b"<script>alert(1)</script>", id="html-named-png"),
        pytest.param("animation.gif", _image_bytes("GIF"), id="gif"),
        pytest.param("huge.png", b"\x89PNG" + b"\0" * TOO_LARGE, id="too-large"),
    ],
)
def test_rejects_invalid_image(
    admin_client: Client,
    media_root: Path,
    endpoint: Endpoint,
    filename: str,
    content: bytes,
) -> None:
    obj = endpoint.create()

    result = endpoint.post(admin_client, obj, SimpleUploadedFile(filename, content))

    assert result["status_code"] == 400
    assert result["status"] == "error"
    assert result["message"]
    obj.refresh_from_db()
    assert not getattr(obj, endpoint.field)
    assert not _stored_files(media_root)


@pytest.mark.parametrize("endpoint", AUDIO_ENDPOINTS, ids=lambda e: e.url_name)
def test_stores_valid_audio(admin_client: Client, endpoint: Endpoint) -> None:
    obj = endpoint.create()
    upload = SimpleUploadedFile("sound.mp3", b"ID3", content_type="audio/mpeg")

    result = endpoint.post(admin_client, obj, upload)

    assert result["status_code"] == 200, result
    obj.refresh_from_db()
    assert getattr(obj, endpoint.field)


@pytest.mark.parametrize("endpoint", AUDIO_ENDPOINTS, ids=lambda e: e.url_name)
@pytest.mark.parametrize(
    ("filename", "content"),
    [
        pytest.param("evil.html", b"ID3", id="wrong-extension"),
        pytest.param("sound.backup.mp3", b"ID3", id="two-extensions"),
        pytest.param("sound.mp3", b"<script>alert(1)</script>", id="not-audio"),
        pytest.param("sound.mp3", b"ID3" + b"\0" * TOO_LARGE, id="too-large"),
    ],
)
def test_rejects_invalid_audio(
    admin_client: Client,
    media_root: Path,
    endpoint: Endpoint,
    filename: str,
    content: bytes,
) -> None:
    obj = endpoint.create()

    result = endpoint.post(admin_client, obj, SimpleUploadedFile(filename, content))

    assert result["status_code"] == 400
    assert result["status"] == "error"
    assert result["message"]
    obj.refresh_from_db()
    assert not getattr(obj, endpoint.field)
    assert not _stored_files(media_root)

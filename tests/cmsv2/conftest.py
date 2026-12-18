"""
Shared fixtures for the cmsv2 tests.
"""

from collections.abc import Callable, Generator
from itertools import count
from pathlib import Path
from unittest import mock

import pytest
from django.contrib.auth.models import Group, Permission, User
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import UploadedFile
from pytest_django import Settings

from lunes_cms.cmsv2.models import Area, Word
from tests.cmsv2.helpers import PermissionClient


@pytest.fixture(autouse=True)
def bypass_audio_conversion() -> Generator[None, None, None]:
    """
    Word.save() runs ``convert_audio()`` (ffmpeg re-encodes the mp3) when an
    audio file is set. Tests feed dummy bytes through, so skip the conversion.
    """
    with mock.patch.object(Word, "convert_audio", lambda self: None):
        yield


def _fake_probe(uploaded_file: UploadedFile) -> None:
    """Accept the dummy mp3 bytes of the tests, reject anything else."""
    content = uploaded_file.read(3)
    uploaded_file.seek(0)
    if content != b"ID3":
        raise ValidationError({"audio": "Invalid audio file"})


@pytest.fixture(autouse=True)
def bypass_audio_probe() -> Generator[None, None, None]:
    """
    The upload views probe audio with ffmpeg, which isn't installed everywhere
    (e.g. CI). Stand in for the probe, accepting files that start like an mp3.
    """
    with mock.patch("lunes_cms.cmsv2.uploads.validate_audio_upload", _fake_probe):
        yield


@pytest.fixture
def main_app_area(db: None) -> Area:
    """
    The main app area, seeded by migration 0038 into every database, this
    test one included — so it is fetched here rather than created again.
    """
    return Area.objects.get(is_main_app=True)


@pytest.fixture
def client_with_permissions(db: None) -> Callable[..., PermissionClient]:
    """
    Build a client logged in as a user whose group grants exactly the given
    cmsv2 permissions, like the groups of the editors in production.

    The user is made an administrator of the main app area, the same as a
    main catalog editor in production has to be assigned explicitly (#1016)
    for the permissions to see or change anything at all.
    """
    counter = count(1)

    def create(*codenames: str) -> PermissionClient:
        name = f"editor-{next(counter)}"
        group = Group.objects.create(name=f"group-of-{name}")
        group.permissions.set(
            Permission.objects.filter(
                content_type__app_label="cmsv2", codename__in=codenames
            )
        )
        user = User.objects.create_user(f"user-of-{name}")
        user.groups.add(group)
        Area.objects.get(is_main_app=True).admins.add(user)
        return PermissionClient(user)

    return create


@pytest.fixture
def media_root(settings: Settings, tmp_path: Path) -> Path:
    settings.MEDIA_ROOT = str(tmp_path)
    return tmp_path

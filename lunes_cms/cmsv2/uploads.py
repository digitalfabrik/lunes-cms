"""
Validation of the files editors upload through the admin AJAX views.

These views assign the uploaded file to the model field directly instead of
going through a form, so they have to run the checks a form would otherwise
run before anything is written to the media directory.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.utils.translation import gettext_lazy as _
from PIL import Image

from lunes_cms.core.audio import validate_audio_upload

from .validators import (
    validate_file_extension,
    validate_file_size,
    validate_multiple_extensions,
)

if TYPE_CHECKING:
    from django.core.files.uploadedfile import UploadedFile
    from django.utils.functional import _StrOrPromise

#: The image formats editors may upload, with the extension each is stored under
ALLOWED_IMAGE_FORMATS = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}


def validate_image_upload(uploaded_file: UploadedFile) -> None:
    """
    Check that an uploaded file is a JPEG, PNG or WebP image of at most 5 MB.

    The format is read from the file's content, not from its name, and the
    file is renamed to the extension of that format: the name the client sent
    decides nothing about how the stored file is served later.

    Args:
        uploaded_file: The file from ``request.FILES``

    Raises:
        ValidationError: If the file is too large or not an allowed image
    """
    validate_file_size(uploaded_file)
    try:
        with Image.open(uploaded_file) as image:
            image_format = image.format
            image.verify()
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as e:
        raise ValidationError(_("Invalid image file! Use: .jpg .png .webp")) from e
    finally:
        uploaded_file.seek(0)
    if image_format not in ALLOWED_IMAGE_FORMATS:
        raise ValidationError(_("Invalid image file! Use: .jpg .png .webp"))
    stem = Path(uploaded_file.name or "").stem or "image"
    uploaded_file.name = stem + ALLOWED_IMAGE_FORMATS[image_format]


def validate_audio_file_upload(uploaded_file: UploadedFile) -> None:
    """
    Run the checks of the model's audio fields and probe the file with ffmpeg.

    Args:
        uploaded_file: The file from ``request.FILES``

    Raises:
        ValidationError: If the file is too large, has a wrong extension or
            contains no audio stream
    """
    validate_file_extension(uploaded_file)
    validate_multiple_extensions(uploaded_file)
    validate_file_size(uploaded_file)
    validate_audio_upload(uploaded_file)


def clean_upload(
    uploaded_file: UploadedFile | None,
    validate: Callable[[UploadedFile], None],
    missing_message: _StrOrPromise,
) -> UploadedFile:
    """
    Return the uploaded file once ``validate`` accepted it.

    Args:
        uploaded_file: The file from ``request.FILES``, ``None`` if none was sent
        validate: The validator to run on the file
        missing_message: The error to report when no file was sent

    Raises:
        ValidationError: If no file was sent or the file is invalid
    """
    if uploaded_file is None:
        raise ValidationError(missing_message)
    validate(uploaded_file)
    return uploaded_file


def invalid_upload(error: ValidationError) -> JsonResponse:
    """
    The JSON answer for an upload that failed validation.

    The admin JavaScript shows the message of the response to the user.
    """
    return JsonResponse(
        {"status": "error", "message": " ".join(error.messages)}, status=400
    )

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from django.contrib.auth.models import AnonymousUser, User
from django.db import models
from django.db.models.fields.files import ImageFieldFile
from django.utils.functional import lazy
from django.utils.html import format_html
from django.utils.safestring import SafeString
from django.utils.translation import gettext_lazy as _
from PIL import Image

from ..utils import create_resource_path, make_safe_filename

if TYPE_CHECKING:
    from .unit import UnitWordRelation
    from .word import Word


class SingularArticle(models.IntegerChoices):
    """Possible singular articles"""

    NONE = 0, "keiner"
    DER = 1, "der"
    DIE = 2, "die"
    DAS = 3, "das"
    DIE_PLURAL = 4, "die (Plural)"


class PluralArticle(models.IntegerChoices):
    """Possible plural articles"""

    NONE = 0, "keiner"
    DIE_PLURAL = 1, "die (Plural)"


class WordType(models.TextChoices):
    """Possible word types"""

    NOUN = "Nomen", _("Noun")
    VERB = "Verb", _("Verb")
    ADJECTIVE = "Adjektiv", _("Adjective")
    NUMERAL = "Numeral", _("Numeral")
    PRONOUN = "Pronomen", _("Pronoun")
    ADVERB = "Adverb", _("Adverb")


class GrammaticalGenders(models.IntegerChoices):
    """Possible grammatical genders"""

    NONE = 0, "kein"
    MASCULINUM = 1, "Maskulinum"
    FEMININUM = 2, "Femininum"
    NEUTRUM = 3, "Neutrum"
    PLURAL = 4, "Plural"


class CheckStatus(models.TextChoices):
    """Possible states for unchecked/checked audios and images"""

    CONFIRMED = "CONFIRMED", _("Confirmed")
    NOT_CHECKED = "NOT_CHECKED", _("Not Checked")


class ImageSource(models.TextChoices):
    """
    Where an image came from, and whether it carries the AI-disclosure label
    (EU AI Act Art. 50, issue #936)
    """

    UNKNOWN = "UNKNOWN", _("Unknown")
    UPLOADED = "UPLOADED", _("Uploaded")
    AI_UNLABELED = "AI_UNLABELED", _("AI-generated without label")
    AI_LABELED = "AI_LABELED", _("AI-generated with label")
    AI_MARKED = "AI_MARKED", _("AI-generated, labeled afterwards")


#: The image sources of AI-generated images, whether they carry the label or not
AI_IMAGE_SOURCES = frozenset(
    (ImageSource.AI_UNLABELED, ImageSource.AI_LABELED, ImageSource.AI_MARKED)
)


def resolve_image_source(
    current: str, has_image: bool, image_updated: bool, explicit: str | None
) -> str:
    """
    Decide the ``image_source`` a Word or UnitWordRelation is saved with.

    Code that stores a generated image passes its source explicitly. Any other
    change of the image is an upload, and a removed image has no source.

    :param current: The source currently set on the instance
    :param has_image: Whether the instance has an image after this save
    :param image_updated: Whether the image changed with this save
    :param explicit: The source the caller passed to ``save()``, if any
    :return: The source to store
    """
    if not has_image:
        return ImageSource.UNKNOWN
    if explicit is not None:
        return explicit
    if image_updated:
        return ImageSource.UPLOADED
    return current


def clear_image_generation(instance: Word | UnitWordRelation) -> None:
    """
    Forget the prompt and model a Word's or UnitWordRelation's image was
    generated with (#1145), because the image was removed or replaced by one
    that wasn't generated.

    Code that stores a generated image sets both and passes ``image_source``
    to ``save()``, which keeps them.

    :param instance: The Word or UnitWordRelation that is about to be saved
    """
    instance.image_prompt = None
    instance.image_model = ""


#: Shown next to every control that uploads a vocabulary image (#1085)
IMAGE_UPLOAD_WARNING = _(
    "Please do not upload photos in which a real person can be recognized (e.g. "
    "by their face). Body parts without identifying features are fine."
)


def image_upload_warning_html() -> SafeString:
    """
    Render :data:`IMAGE_UPLOAD_WARNING` as a warning sign which shows the
    warning on hover, so it does not take up much space next to the controls.

    :return: The warning as HTML
    """
    return format_html(
        '<span class="image-upload-warning" title="{}" aria-label="{}" role="img">'
        "⚠️</span>",
        IMAGE_UPLOAD_WARNING,
        IMAGE_UPLOAD_WARNING,
    )


#: :func:`image_upload_warning_html` for places that are set up at import time
image_upload_warning_html_lazy = lazy(image_upload_warning_html, SafeString)


class ReviewStatus(models.TextChoices):
    """Possible states for reviews"""

    PENDING = "PENDING", _("Pending Review")
    CHANGE_REQUESTED = "CHANGE_REQUESTED", _("Change requested")
    APPROVED = "APPROVED", _("Approved")
    REJECTED = "REJECTED", _("Rejected")
    CANNOT_BE_ASSESSED = "CANNOT_BE_ASSESSED", _("Cannot be assessed")


class ChangeRequestReason(models.TextChoices):
    """Possible reasons a reviewer can give when requesting a change for a word."""

    CONTENT_ERROR = "CONTENT_ERROR", _("Content error")
    MISSING_INFORMATION = "MISSING_INFORMATION", _("Missing information")
    WRONG_WORD = "WRONG_WORD", _("Wrong word")
    BAD_IMAGE_QUALITY = "BAD_IMAGE_QUALITY", _("Bad image quality")
    BAD_AUDIO_QUALITY = "BAD_AUDIO_QUALITY", _("Bad audio quality")
    BAD_EXAMPLE_SENTENCE_QUALITY = "BAD_EXAMPLE_SENTENCE_QUALITY", _(
        "Bad quality of example sentence"
    )
    BAD_EXAMPLE_SENTENCE_AUDIO_QUALITY = "BAD_EXAMPLE_SENTENCE_AUDIO_QUALITY", _(
        "Bad quality of example sentence audio"
    )
    OTHER = "OTHER", _("Other")


class RejectionReason(models.TextChoices):
    """Possible reasons a reviewer can give when rejecting a word."""

    CONTENT_ERROR = "CONTENT_ERROR", _("Content error")
    NOT_RELEVANT = "NOT_RELEVANT", _("Word is not relevant")
    DUPLICATE = "DUPLICATE", _("Duplicate")
    OTHER = "OTHER", _("Other")


class CannotBeAssessedReason(models.TextChoices):
    """Possible reasons a reviewer can give when a word cannot be assessed."""

    OUTSIDE_EXPERTISE = "OUTSIDE_EXPERTISE", _("Outside my area of expertise")
    MISSING_CONTEXT = "MISSING_CONTEXT", _("Not enough context")
    WORD_TOO_GENERIC = "WORD_TOO_GENERIC", _("The word is too generic")
    OTHER = "OTHER", _("Other")


class NotificationType(models.TextChoices):
    """Possible types of internal notifications, see #1038"""

    REVIEW_COMPLETED = "REVIEW_COMPLETED", _("Expert finished a review")
    MANY_REJECTIONS = "MANY_REJECTIONS", _("Expert flagged many words")
    SLOW_EXPERT = "SLOW_EXPERT", _("Expert is behind on reviews")


class ProgressStatus(models.TextChoices):
    """Possible states for the progress of a review"""

    IN_REVIEW = "IN_REVIEW", _("In review")
    COMPLETED = "COMPLETED", _("Completed")


class AIGenerationEvent(models.TextChoices):
    """Kinds of content that can be generated by AI"""

    IMAGE = "IMAGE", _("Image")
    WORD_AUDIO = "WORD_AUDIO", _("Word audio")
    EXAMPLE_SENTENCE = "EXAMPLE_SENTENCE", _("Example sentence")
    EXAMPLE_SENTENCE_AUDIO = "EXAMPLE_SENTENCE_AUDIO", _("Example sentence audio")


def convert_image_to_webp(image_field: ImageFieldFile) -> bool:
    """
    Converts an ImageField's file to WebP format in-place.

    Opens the existing file, saves it as WebP with quality=85, removes the
    original file if the extension changed, and updates image_field.name.

    :param image_field: An ImageField (FieldFile) whose file is already saved to disk.
    :type image_field: django.db.models.fields.files.FieldFile

    :return: True if the file was converted and renamed, False if already WebP.
    :rtype: bool
    """
    if not image_field:
        return False

    old_path = image_field.path
    old_name = image_field.name
    # `image_field` was truthy above, and FieldFile.__bool__ is defined as
    # bool(self.name), so the name is guaranteed to be a non-empty string here.
    assert old_name is not None
    new_path = os.path.splitext(old_path)[0] + ".webp"
    new_name = os.path.splitext(old_name)[0] + ".webp"

    if old_path == new_path:
        return False

    img = Image.open(old_path)
    img.save(new_path, format="WEBP", quality=85)
    os.remove(old_path)
    image_field.name = new_name
    return True


def convert_umlaute_images(_: models.Model, filename: str) -> str:
    """
    Convert file name of images to handle all kind of characters (including "Umlaute" etc.).


    :param filename: name of the file
    :type filename: str

    :return: file path of converted image
    :rtype: str
    """
    return create_resource_path("images", filename)


def convert_umlaute_audio(_: models.Model, filename: str) -> str:
    """
    Convert file name of audios to handle all kind of
    characters (including "Umlaute" etc.).

    :param filename: name of the file
    :type filename: str

    :return: file path of converted audio
    :rtype: str
    """
    stem = os.path.splitext(os.path.basename(filename))[0]
    # convert_audio() re-saves the file as "<name>-conv.mp3"; keep the base name.
    if stem.endswith("-conv"):
        stem = stem[: -len("-conv")]
    safe_stem = make_safe_filename(stem) or "audio"
    return os.path.join("audio", f"{safe_stem}.mp3")


def upload_sponsor_logos(_: models.Model, filename: str) -> str:
    """
    Upload path for sponsor logos


    :param filename: name of the file
    :type filename: str

    :return: file path for sponsor logos
    :rtype: str
    """
    return create_resource_path("sponsors", filename)


def upload_area_logos(_: models.Model, filename: str) -> str:
    """
    Upload path for area logos

    :param filename: name of the file
    :type filename: str

    :return: file path for area logos
    :rtype: str
    """
    return create_resource_path("areas", filename)


def is_reviewer(user: User | AnonymousUser) -> bool:
    """
    Check if the user is a reviewer.

    :param user: the user to check
    :return: whether the user has the review permission
    """
    return user.has_perm("cmsv2.can_review")


def should_redirect_to_expert_view(user: User | AnonymousUser) -> bool:
    """
    Whether the user should be redirected to expert view.
    """
    return not user.is_superuser and is_reviewer(user)


def get_color_by_review_status(review_status: str) -> str:
    """
    Get css class name for review status
    """
    if review_status == ReviewStatus.CHANGE_REQUESTED:
        return "bg-warning"
    if review_status == ReviewStatus.APPROVED:
        return "bg-success"
    if review_status == ReviewStatus.REJECTED:
        return "bg-danger"
    if review_status == ReviewStatus.CANNOT_BE_ASSESSED:
        return "bg-secondary"
    return "bg-primary"


def get_initials_of_user(user: User) -> str:
    """
    Get the initials of a user
    """
    full_name_split = user.get_full_name().split()
    if not full_name_split:
        return user.username[:1]
    first_initial = full_name_split[0][0]
    last_initial = full_name_split[-1][0] if len(full_name_split) > 1 else ""
    return first_initial[0] + last_initial

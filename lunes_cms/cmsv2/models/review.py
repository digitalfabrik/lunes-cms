from __future__ import annotations

from typing import Any, TYPE_CHECKING

from django.conf import settings
from django.db import models
from django.db.models.fields.files import FieldFile, ImageFieldFile
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from ..utils import create_resource_path
from .static import (
    ProgressStatus,
    ReviewStatus,
)

if TYPE_CHECKING:
    from . import Unit, UnitWordRelation, Word


def upload_review_suggestions(_: models.Model, filename: str) -> str:
    """
    Upload path for reviewer-suggested images.
    """
    return create_resource_path("review_suggestions", filename)


class Review(models.Model):
    """
    Model for a single review
    """

    unit_word = models.ForeignKey(
        "UnitWordRelation",
        on_delete=models.CASCADE,
        related_name="review_assignments",
        verbose_name=_("word"),
    )
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="review_assignments",
        verbose_name=_("reviewer"),
    )
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="created_review_assignments",
        verbose_name=_("assigned by"),
    )
    reason = models.CharField(max_length=20, default="", verbose_name=_("reason"))
    comment = models.CharField(
        blank=True, max_length=120, default="", verbose_name=_("comment")
    )
    assigned_at = models.DateTimeField(auto_now_add=True, verbose_name=_("assigned at"))
    completed_at = models.DateTimeField(
        null=True, blank=True, verbose_name=_("completed at")
    )
    review_status = models.CharField(
        max_length=20,
        choices=ReviewStatus.choices,
        default=ReviewStatus.PENDING,
        verbose_name=_("review status"),
    )
    # Marks the priority of this review in the reviewer view. Lowest priority first
    review_priority = models.IntegerField(default=0, verbose_name=_("review priority"))

    @property
    def progress_status(self) -> ProgressStatus:
        """Returns the status of a review"""
        return (
            ProgressStatus.IN_REVIEW
            if not self.completed_at
            else ProgressStatus.COMPLETED
        )

    def save(self, *args: Any, **kwargs: Any) -> None:
        """
        Saves the Review and sets the completed_at value
        :param args: Further arguments
        :param kwargs: Further keyword arguments
        :return:
        """
        if self.completed_at is None and self.review_status != ReviewStatus.PENDING:
            self.completed_at = timezone.now()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.unit_word} – {self.reviewer}"

    @property
    def word_type(self) -> str:
        """Returns the human-readable word type of a reviewed word"""
        return self.unit_word.word.get_word_type_display()

    word_type.fget.short_description = _("Word type")  # type: ignore[attr-defined]

    @property
    def unit(self) -> Unit:
        """Returns the unit of a reviewed word"""
        return self.unit_word.unit

    unit.fget.short_description = _("Unit")  # type: ignore[attr-defined]

    @property
    def image(self) -> ImageFieldFile:
        """
        Returns the image shown for the reviewed word in its unit, falling back
        to the word's own image if the unit has none
        """
        return self.unit_word.image or self.unit_word.word.image

    image.fget.short_description = _("Image")  # type: ignore[attr-defined]

    @property
    def audio(self) -> FieldFile:
        """Returns the audio of the word being reviewed"""
        return self.unit_word.word.audio

    audio.fget.short_description = _("Audio")  # type: ignore[attr-defined]

    @property
    def example_sentence_source(self) -> UnitWordRelation | Word:
        """
        Returns the object whose example sentence is shown for the reviewed word:
        the unit's own one if it has one, otherwise the word's. Sentence and audio
        are both read from it, so they never come from different sources.
        """
        if self.unit_word.example_sentence:
            return self.unit_word
        return self.unit_word.word

    class Meta:
        """
        Meta class for Review model.
        """

        constraints = [
            models.UniqueConstraint(
                fields=["unit_word", "reviewer"], name="unique_review_assignment"
            )
        ]
        verbose_name = _("Review")
        verbose_name_plural = _("Reviews")
        permissions = [
            ("can_review", _("Can review assigned reviews")),
            ("can_assign_reviews", _("Can assign reviews to users")),
        ]

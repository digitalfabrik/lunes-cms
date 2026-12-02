from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from django.conf import settings
from django.contrib.auth.models import Group
from django.core.files import File
from django.db import models
from django.db.models.fields.files import ImageFieldFile
from django.utils.safestring import SafeString
from django.utils.translation import gettext_lazy as _

from lunes_cms.core.audio import run_ffmpeg, validate_audio_upload

from ..utils import get_image_tag, make_safe_filename, word_to_string
from ..validators import (
    validate_file_extension,
    validate_file_size,
    validate_multiple_extensions,
)
from .area import Area
from .job import default_area_id
from .static import (
    AI_IMAGE_SOURCES,
    CheckStatus,
    clear_image_generation,
    convert_image_to_webp,
    convert_umlaute_audio,
    convert_umlaute_images,
    GrammaticalGenders,
    ImageSource,
    PluralArticle,
    resolve_image_source,
    SingularArticle,
    WordType,
)


class Word(models.Model):
    """
    Represents a single word with various linguistic attributes,
    including its type, grammatical features, associated audio, and images.
    """

    word_type = models.CharField(
        max_length=255,
        choices=WordType.choices,
        default="",
        verbose_name=_("word type"),
    )
    word = models.CharField(max_length=255, verbose_name=_("word"))
    grammatical_gender = models.IntegerField(
        choices=GrammaticalGenders.choices,
        verbose_name=_("Grammatical gender"),
        blank=True,
        null=True,
    )
    singular_article = models.IntegerField(
        choices=SingularArticle.choices,
        default="",
        verbose_name=_("singular article"),
    )
    plural = models.CharField(
        max_length=255,
        verbose_name=_("plural"),
        blank=True,
        default="",
    )
    plural_article = models.IntegerField(
        choices=PluralArticle.choices,
        verbose_name=_("plural article"),
        blank=True,
        null=True,
    )
    pronunciation = models.CharField(
        max_length=255,
        blank=True,
        default="",
        verbose_name=_("pronunciation"),
        help_text=_(
            "Only for loanwords that the speech synthesis mispronounces (e.g. "
            "'Baiser'). Write how the word should sound, spelled out in German "
            "(e.g. 'Besee') - not phonetic notation! Leave empty otherwise."
        ),
    )
    audio = models.FileField(
        upload_to=convert_umlaute_audio,
        validators=[
            validate_file_extension,
            validate_file_size,
            validate_multiple_extensions,
        ],
        blank=True,
        null=True,
        verbose_name=_("audio"),
    )
    audio_check_status = models.CharField(
        max_length=20,
        choices=CheckStatus.choices,
        null=True,
        verbose_name=_("audio check status"),
        default=CheckStatus.NOT_CHECKED,
    )
    audio_checked_identifier = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        verbose_name=_("audio checked identifier"),
    )
    example_sentence = models.TextField(verbose_name=_("example sentence"), blank=True)
    example_sentence_audio = models.FileField(
        upload_to=convert_umlaute_audio,
        validators=[
            validate_file_extension,
            validate_file_size,
            validate_multiple_extensions,
        ],
        blank=True,
        null=True,
        verbose_name=_("example sentence audio"),
    )
    example_sentence_check_status = models.CharField(
        max_length=20,
        choices=CheckStatus.choices,
        null=True,
        verbose_name=_("example sentence check status"),
        default=CheckStatus.NOT_CHECKED,
    )
    example_sentence_audio_regenerated = models.BooleanField(
        default=False,
        verbose_name=_("example sentence audio regenerated"),
        help_text=_(
            "Indicates whether the audio has been regenerated with the new TTS model."
        ),
    )
    creation_date = models.DateTimeField(
        auto_now_add=True, verbose_name=_("creation date")
    )
    modified_at = models.DateTimeField(auto_now=True, verbose_name=_("modified at"))
    created_by = models.ForeignKey(
        max_length=255,
        null=True,
        blank=True,
        verbose_name=_("group"),
        to=Group,
        on_delete=models.SET_NULL,
    )
    creator_is_admin = models.BooleanField(default=True, verbose_name=_("admin"))
    created_by_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name=_("creator"),
        related_name="created_words",
    )
    image = models.ImageField(
        upload_to=convert_umlaute_images, blank=True, verbose_name=_("image")
    )
    image_check_status = models.CharField(
        max_length=20,
        choices=CheckStatus.choices,
        null=True,
        verbose_name=_("image check status"),
        default=CheckStatus.NOT_CHECKED,
    )
    image_source = models.CharField(
        max_length=20,
        choices=ImageSource.choices,
        default=ImageSource.UNKNOWN,
        editable=False,
        verbose_name=_("image source"),
    )
    image_prompt = models.ForeignKey(
        "ImagePrompt",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        editable=False,
        related_name="words",
        verbose_name=_("image prompt"),
        help_text=_("The prompt the image was generated with."),
    )
    image_model = models.CharField(
        max_length=255,
        blank=True,
        editable=False,
        verbose_name=_("image model"),
        help_text=_("The model the image was generated with."),
    )
    show_people = models.BooleanField(
        null=True,
        blank=True,
        editable=False,
        verbose_name=_("show people"),
        help_text=_(
            "Whether generated images of the word show people. Empty until it "
            "has been decided."
        ),
    )
    show_people_overridden = models.BooleanField(
        default=False,
        editable=False,
        verbose_name=_("show people set by an editor"),
        help_text=_(
            "Whether an editor has set show people instead of keeping the "
            "automatic decision."
        ),
    )
    v1_id = models.IntegerField(null=True, blank=True, editable=False)
    area = models.ForeignKey(
        Area,
        on_delete=models.PROTECT,
        default=default_area_id,
        related_name="words",
        verbose_name=_("area"),
        help_text=_(
            "Words of an area are only visible to the administrators of that "
            "area. A word can only be used in units of its own area."
        ),
    )

    def clean(self) -> None:
        """Validate changed audio with ffmpeg before saving to prevent storing invalid audio."""
        super().clean()
        if not self.audio:
            return
        previous = Word.objects.filter(pk=self.pk).first() if self.pk else None
        audio_will_convert = not previous or (
            previous.assemble_audio_checked_identifier()
            != self.assemble_audio_checked_identifier()
        )
        if not audio_will_convert:
            return
        validate_audio_upload(self.audio.file)

    def convert_audio(self) -> None:
        """
        Converts the uploaded audio file to MP3 format and sets, but doesn't save, it as a Django File object.
        """
        if not self.audio:
            return

        original_name = self.audio.name
        file_path = self.audio.path
        new_path = str(Path(file_path).with_suffix("")) + "-conv.mp3"
        run_ffmpeg("-i", file_path, "-b:a", "44.1k", new_path)

        # Store the re-encoded file under a deterministic, word-derived name.
        # Drop the just-uploaded source file and any stale file already sitting
        # at the target name, so the result is exactly one "<word>.mp3" with no
        # random suffix and no orphan left behind.
        target_filename = f"{make_safe_filename(self.word) or 'audio'}.mp3"
        target_name = self.audio.field.generate_filename(self, target_filename)
        storage = self.audio.storage
        # `self.audio` was truthy above, and FieldFile.__bool__ is defined as
        # bool(self.name), so the name is guaranteed to be a non-empty string here.
        assert original_name is not None
        storage.delete(original_name)
        if storage.exists(target_name):
            storage.delete(target_name)

        with open(new_path, "rb") as file:
            self.audio.save(target_filename, File(file), save=False)

        os.remove(new_path)

    def save(self, *args: Any, image_source: str | None = None, **kwargs: Any) -> None:
        """
        Overrides the default save method to handle audio conversion and
        update check statuses for audio and image files.

        Code that stores a generated image passes ``image_source``; any other
        new image is recorded as an upload.
        """
        previous_word = Word.objects.get(pk=self.pk) if self.pk else None
        audio_updated = self._audio_changed(previous_word)
        image_updated = self._image_changed(previous_word)
        self.image_source = resolve_image_source(
            self.image_source, bool(self.image), image_updated, image_source
        )
        if not self.image or (image_updated and image_source is None):
            clear_image_generation(self)

        if self._pronunciation_changed(previous_word):
            self._flag_stale_audio_for_review()
        self._update_audio_status(previous_word, audio_updated)
        self._update_image_status(image_updated)
        self._handle_example_sentence_change(previous_word)

        super().save(*args, **kwargs)
        self._post_save_conversions(audio_updated, image_updated)

    def _audio_changed(self, previous_word: "Word | None") -> bool:
        return bool(not self.pk and self.audio) or bool(
            self.pk
            and previous_word
            and previous_word.assemble_audio_checked_identifier()
            != self.assemble_audio_checked_identifier()
        )

    def _image_changed(self, previous_word: "Word | None") -> bool:
        return bool(not self.pk and self.image) or bool(
            self.pk and previous_word and previous_word.image != self.image
        )

    def _update_audio_status(
        self, previous_word: "Word | None", audio_updated: bool
    ) -> None:
        if audio_updated:
            self.audio_check_status = CheckStatus.NOT_CHECKED
            self.audio_checked_identifier = self.assemble_audio_checked_identifier()
        if not self.audio:
            self.audio_check_status = CheckStatus.NOT_CHECKED
            self.audio_checked_identifier = None
        elif (
            previous_word
            and previous_word.audio_check_status != self.audio_check_status
        ):
            self.audio_checked_identifier = self.assemble_audio_checked_identifier()

    def _update_image_status(self, image_updated: bool) -> None:
        if image_updated:
            self.image_check_status = CheckStatus.NOT_CHECKED
        if not self.image:
            self.image_check_status = CheckStatus.NOT_CHECKED

    def _handle_example_sentence_change(self, previous_word: "Word | None") -> None:
        example_sentence_changed = bool(
            self.pk
            and previous_word
            and previous_word.example_sentence != self.example_sentence
        )
        if example_sentence_changed:
            assert previous_word is not None
            self.example_sentence_check_status = CheckStatus.NOT_CHECKED
            if not self.example_sentence.strip() and (
                previous_word.example_sentence_audio
            ):
                previous_word.example_sentence_audio.delete(save=False)
                self.example_sentence_audio = None
        if not self.example_sentence or not self.example_sentence.strip():
            self.example_sentence_check_status = CheckStatus.NOT_CHECKED

    def _pronunciation_changed(self, previous_word: "Word | None") -> bool:
        return bool(
            self.pk
            and previous_word
            and previous_word.pronunciation != self.pronunciation
        )

    def _flag_stale_audio_for_review(self) -> None:
        if self.audio:
            self.audio_check_status = CheckStatus.NOT_CHECKED
        if self.example_sentence_audio:
            self.example_sentence_check_status = CheckStatus.NOT_CHECKED
        self.unit_word_relations.exclude(example_sentence_audio="").exclude(
            example_sentence_audio__isnull=True
        ).update(example_sentence_check_status=CheckStatus.NOT_CHECKED)

    def _post_save_conversions(self, audio_updated: bool, image_updated: bool) -> None:
        if audio_updated:
            self.convert_audio()
            super().save(update_fields=["audio"])
        if image_updated and convert_image_to_webp(self.image):
            super().save(update_fields=["image"])

    def assemble_audio_checked_identifier(self) -> str | None:
        """
        Assembles an identifier for the audio file, typically its URL,
        used to track changes for audio checking.

        Returns:
            str or None: The URL of the audio file if it exists, otherwise None.
        """
        return self.audio.url if self.audio else None

    def singular_article_for_audio_generation(self) -> str:
        """Get singular article for audio generation."""
        if self.singular_article == SingularArticle.NONE:
            return ""
        if self.singular_article == SingularArticle.DIE_PLURAL:
            return "die"
        return SingularArticle(self.singular_article).label

    def text_for_audio_generation(self) -> str:
        """
        The text spoken for this word's own audio: article plus term (or pronunciation)
        """
        spoken_term = self.pronunciation or self.word
        return f"{self.singular_article_for_audio_generation()} {spoken_term}".strip()

    def image_tag(self, width: int = 120) -> SafeString:
        """
        Generates an HTML image tag for the word's associated image.

        Args:
            width (int, optional): The desired width of the image in pixels. Defaults to 120.

        Returns:
            str: An HTML `<img>` tag if an image exists, otherwise an empty string.
        """
        return get_image_tag(self.image, width)

    image_tag.short_description = ""  # type: ignore[attr-defined]

    def images_for_api(self) -> list[ImageFieldFile]:
        """
        Returns all images that belong to this word to be returned in the api.
        By default, this only includes the default image of this word, if it is checked.
        If the unit word relations for this word have been set, their images will be used as well.

        Returns:
            list[str]: A list of images that belong to this word.
        """
        return [image for image, _source in self._images_and_sources_for_api()]

    def ai_generated_images_for_api(self) -> list[ImageFieldFile]:
        """
        Returns the images of :meth:`images_for_api` that are AI-generated, so that
        clients can disclose them as such (EU AI Act Art. 50, issue #936).

        Returns:
            list[str]: A list of the AI-generated images of this word.
        """
        return [
            image
            for image, source in self._images_and_sources_for_api()
            if source in AI_IMAGE_SOURCES
        ]

    def _images_and_sources_for_api(self) -> list[tuple[ImageFieldFile, str]]:
        """
        The images of :meth:`images_for_api`, each with its image source.
        """
        images = [
            (relation.image, relation.image_source)
            for relation in getattr(self, "unit_word_relations_of_job", [])
        ]
        if self.image_check_status == CheckStatus.CONFIRMED:
            images.append((self.image, self.image_source))

        return images

    @property
    def singular_article_as_text(self) -> str:
        """
        Returns:
            str: The singular article of this word as text
        """
        return SingularArticle(self.singular_article).label

    @property
    def plural_article_as_text(self) -> str:
        """
        Returns:
            str: The plural article of this word as text
        """
        if not self.plural_article:
            return ""
        return PluralArticle(self.plural_article).label

    @property
    def as_str_with_article(self) -> str:
        """
        :return: The word with the article as text
        """
        if self.singular_article == SingularArticle.NONE:
            return self.word
        return f"{self.singular_article_as_text} {self.word}"

    def __str__(self) -> str:
        """
        Returns a string representation of the Word instance, which is its actual word.

        Returns:
            str: The word itself.
        """
        return word_to_string(self)

    class Meta:
        """
        Meta options for the Word model.
        """

        verbose_name = _("Word")
        verbose_name_plural = _("Words")

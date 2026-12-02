from __future__ import annotations

from typing import Any, TYPE_CHECKING

from django.conf import settings as django_settings
from django.contrib.auth.models import Group
from django.db import models
from django.db.models.fields.files import ImageFieldFile
from django.urls import reverse
from django.utils.functional import cached_property
from django.utils.html import escape, format_html
from django.utils.safestring import mark_safe, SafeString
from django.utils.translation import gettext_lazy as _

from ...core import settings
from ..utils import example_sentence_generate_html, get_image_tag
from ..validators import (
    validate_file_extension,
    validate_file_size,
    validate_multiple_extensions,
)
from .area import Area
from .job import default_area_id, Job
from .static import (
    CheckStatus,
    clear_image_generation,
    convert_image_to_webp,
    convert_umlaute_audio,
    convert_umlaute_images,
    image_upload_warning_html,
    ImageSource,
    resolve_image_source,
)
from .word import Word

if TYPE_CHECKING:
    # `_StrOrPromise`/`_StrPromise` only exist in django-stubs, not at runtime.
    from django.utils.functional import _StrPromise


class UnitWordRelation(models.Model):
    """
    Model representing the relationship between Unit and Word models.

    This model serves as a through model for the many-to-many relationship between
    Unit and Word, allowing additional fields like image and image_check_status
    to be stored on the relationship.
    """

    unit = models.ForeignKey(
        "Unit", on_delete=models.CASCADE, related_name="unit_word_relations"
    )
    word = models.ForeignKey(
        Word, on_delete=models.CASCADE, related_name="unit_word_relations"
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
        related_name="unit_word_relations",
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

    def __str__(self) -> str:
        """
        Returns a string representation of the relation, e.g. "Hammer (Tools)".

        Returns:
            str: The word followed by the unit it belongs to.
        """
        return f"{self.word} ({self.unit})"

    def image_tag(self) -> SafeString:
        """
        Generate an HTML image tag for the relation's image.

        Returns:
            str: HTML markup for displaying the image
        """
        return get_image_tag(self.image)

    image_tag.short_description = ""  # type: ignore[attr-defined]

    @cached_property
    def area(self) -> Area:
        """
        Returns:
            Area: The area of this relation
        """
        return self.unit.area

    def clean(self) -> None:
        """
        Check that the word and the unit of this relation share their area.

        Only relations whose unit and word are both known can be checked; a
        row that is still being created in an inline has no unit yet, so its
        formset does the check instead. A relation that is saved already and
        links the same unit and word as before is not checked again: when
        its unit is moved into another area, its word is moved along (see
        :func:`~lunes_cms.cmsv2.areas.move_unit_to_area`), so the word may
        still belong to the old area while the unit is validated.
        """
        super().clean()
        if not self.unit_id or not self.word_id:
            return
        if (
            self.pk is not None
            and UnitWordRelation.objects.filter(
                pk=self.pk, unit_id=self.unit_id, word_id=self.word_id
            ).exists()
        ):
            return
        # Imported here because `areas` imports the models package
        # pylint: disable=import-outside-toplevel
        from ..areas import validate_relation_area

        validate_relation_area(self.unit, self.word)

    def save(self, *args: Any, image_source: str | None = None, **kwargs: Any) -> None:
        """
        Override the save method to handle image and example sentence check status.

        This method ensures that when an image or example sentence is
        updated or removed, its check status is (re)set to "NOT_CHECKED".
        Code that stores a generated image passes ``image_source``; any other
        new image is recorded as an upload.
        """
        previous_relation = (
            UnitWordRelation.objects.get(pk=self.pk) if self.pk else None
        )
        image_updated = (not self.pk and self.image) or (
            self.pk and previous_relation and previous_relation.image != self.image
        )

        example_sentence_changed = (
            self.pk
            and previous_relation
            and previous_relation.example_sentence != self.example_sentence
        )
        if example_sentence_changed:
            assert previous_relation is not None
            self.example_sentence_check_status = CheckStatus.NOT_CHECKED
            if not self.example_sentence.strip() and (
                previous_relation.example_sentence_audio
            ):
                previous_relation.example_sentence_audio.delete(save=False)
                self.example_sentence_audio = None

        if image_updated:
            self.image_check_status = CheckStatus.NOT_CHECKED

        if not self.image:
            self.image_check_status = CheckStatus.NOT_CHECKED

        self.image_source = resolve_image_source(
            self.image_source, bool(self.image), bool(image_updated), image_source
        )
        if not self.image or (image_updated and image_source is None):
            clear_image_generation(self)

        if not self.example_sentence or not self.example_sentence.strip():
            self.example_sentence_check_status = CheckStatus.NOT_CHECKED

        super().save(*args, **kwargs)
        if image_updated and convert_image_to_webp(self.image):
            super().save(update_fields=["image"])

        # A new relation is announced as a new word instead, a removed image
        # leaves nothing to review, and a partial save such as the WebP
        # conversion of an existing image is no new content either.
        if (
            previous_relation
            and image_updated
            and self.image
            and "update_fields" not in kwargs
        ):
            # Imported here because `notifications` imports the models package
            # pylint: disable=import-outside-toplevel
            from ..notifications import notify_image_added

            notify_image_added(self)

    def list_image(self) -> SafeString:
        """
        Generate HTML for displaying the relation's image with controls in the admin list view.

        This method creates HTML that includes the image and buttons for adding,
        replacing, or deleting the image.

        Returns:
            str: HTML markup for displaying the image with controls
        """

        image_html = f'<a href="{escape(f"{settings.MEDIA_URL}{self.image}")}" target="_blank">{get_image_tag(self.image, width=75)}</a>'

        add_title = _("Add image")
        upload_title = _("Upload image")
        delete_title = _("Delete image")
        controls_html = f"""
        <div class="unitword-image-controls" data-unitword-id="{self.id}">
            <button type="button" class="add-unitword-image-btn" style="display: {'none' if self.image else 'inline-flex'};" title="{add_title}">
                <span class="unitword-image-add">+</span>
            </button>
            <button type="button" class="replace-unitword-image-btn" style="display: {'inline-flex' if self.image else 'none'};" title="{upload_title}">
                <span class="unitword-image-replace"><i class="fas fa-upload"></i></span>
            </button>
            <button type="button" class="delete-unitword-image-btn" style="display: {'inline-flex' if self.image else 'none'};" title="{delete_title}">
                <span class="unitword-image-delete">×</span>
            </button>
            <input type="file" class="unitword-image-file-input" style="display: none;" accept="image/*">
        </div>
        """

        return mark_safe(
            f'<div class="unitword-image-container">{image_html}{controls_html}</div>'
        )

    list_image.short_description = _("Image")  # type: ignore[attr-defined]

    def generate_image_link(self) -> str | SafeString:
        """Generate link for image generation."""
        if self.pk:
            url = reverse("cmsv2:unitword_generate_image", args=[self.pk])
            return format_html('<a class="button" href="{}">Generate Image</a>', url)
        return "Save to enable image generation."

    generate_image_link.short_description = _("Generate Image")  # type: ignore[attr-defined]

    def effective_public_images(self) -> list[ImageFieldFile]:
        """
        Returns:
            list[str]: The url to the public images of this unit word relation
        """
        if self.image and self.image_check_status != CheckStatus.CONFIRMED:
            return []
        if self.image and self.image_check_status == CheckStatus.CONFIRMED:
            return [self.image]
        if self.word.image and self.word.image_check_status == CheckStatus.CONFIRMED:
            return [self.word.image]
        return []

    def generate_example_sentence_audio_link(self) -> str | SafeString:
        """Generate link for example sentence audio generation."""
        if self.pk and self.example_sentence and self.example_sentence.strip():
            url = reverse(
                "cmsv2:unitword_generate_example_sentence_audio", args=[self.pk]
            )
            return format_html('<a class="button" href="{}">Generate Audio</a>', url)
        return "-"

    generate_example_sentence_audio_link.short_description = _("Generate Example Sentence Audio")  # type: ignore[attr-defined]

    def example_sentence_generate(self) -> "SafeString | _StrPromise":
        """Display the inline example sentence generation widget."""
        if self.pk:
            return example_sentence_generate_html(
                generate_url=reverse(
                    "cmsv2:unitword_generate_example_sentence_via_openai",
                    args=[self.pk],
                ),
                store_url=reverse(
                    "cmsv2:unitword_store_generated_example_sentence", args=[self.pk]
                ),
            )
        return _("Save to enable example sentence generation.")

    example_sentence_generate.short_description = _("Generate Example Sentence")  # type: ignore[attr-defined]

    def example_sentence_audio_with_player(self) -> str | SafeString:
        """Display audio player and generate button in a single column."""
        audio_html: str | SafeString = ""
        if self.example_sentence_audio:
            audio_html = format_html(
                '<audio controls style="max-width: 100%;"><source src="{}" type="audio/mpeg"></audio><br>',
                self.example_sentence_audio.url,
            )

        generate_html: str | SafeString = ""
        if self.pk and self.example_sentence and self.example_sentence.strip():
            url = reverse(
                "cmsv2:unitword_generate_example_sentence_audio", args=[self.pk]
            )
            generate_html = format_html(
                '<a class="button" href="{}">Generate Audio</a>', url
            )

        if audio_html or generate_html:
            return mark_safe(audio_html + generate_html)
        return "-"

    example_sentence_audio_with_player.short_description = _("example sentence audio")  # type: ignore[attr-defined]

    def image_with_controls(self) -> SafeString:
        """Display image, upload controls, check status, and generate button in a single column."""
        image_html = ""
        if self.image:
            image_html = f'<a href="{escape(f"{settings.MEDIA_URL}{self.image}")}" target="_blank">{get_image_tag(self.image, width=100)}</a><br>'

        add_title = _("Add image")
        upload_title = _("Upload image")
        delete_title = _("Delete image")
        controls_html = f"""
        <div class="unitword-image-controls" data-unitword-id="{self.id}" style="margin-top: 5px;">
            <button type="button" class="add-unitword-image-btn" style="display: {'none' if self.image else 'inline-flex'};" title="{add_title}">
                <span class="unitword-image-add">+</span>
            </button>
            <button type="button" class="replace-unitword-image-btn" style="display: {'inline-flex' if self.image else 'none'};" title="{upload_title}">
                <span class="unitword-image-replace"><i class="fas fa-upload"></i></span>
            </button>
            <button type="button" class="delete-unitword-image-btn" style="display: {'inline-flex' if self.image else 'none'};" title="{delete_title}">
                <span class="unitword-image-delete">×</span>
            </button>
            <input type="file" class="unitword-image-file-input" style="display: none;" accept="image/*">
            {image_upload_warning_html()}
        </div>
        """

        status_html = ""
        if self.image and self.image_check_status:
            status_options = ""
            for value, display in CheckStatus.choices:
                selected = "selected" if self.image_check_status == value else ""
                status_options += (
                    f'<option value="{value}" {selected}>{display}</option>'
                )
            status_html = f"""
            <div style="margin-top: 12px;">
            <select name="unitword_image_check_status_{self.id}" data-unitword-id="{self.id}" class="unitword-image-check-status-select" style="width: 100%;">
                {status_options}
            </select>
            </div>
            """

        generate_html = ""
        if self.pk:
            url = reverse("cmsv2:unitword_generate_image", args=[self.pk])
            generate_html = f'<a class="button" href="{url}" style="display: inline-block; margin-top: 8px;">Generate Image</a>'

        return mark_safe(
            f'<div class="unitword-image-container">{image_html}{controls_html}{status_html}{generate_html}</div>'
        )

    image_with_controls.short_description = _("Image")  # type: ignore[attr-defined]

    def example_sentence_audio_player(self) -> str | SafeString:
        """Display an audio player for the example sentence audio and a button to generate it."""
        audio_html: str | SafeString = ""
        if self.example_sentence_audio:
            audio_html = format_html(
                '<audio controls style="max-width: 100%; margin-bottom: 8px;"><source src="{}" type="audio/mpeg"></audio>',
                self.example_sentence_audio.url,
            )

        generate_html: str | SafeString = ""
        if self.pk and self.example_sentence and self.example_sentence.strip():
            url = reverse(
                "cmsv2:unitword_generate_example_sentence_audio", args=[self.pk]
            )
            generate_html = format_html(
                '<div><a class="button" href="{}">Generate Audio</a></div>', url
            )

        if audio_html or generate_html:
            return mark_safe(audio_html + generate_html)
        return "Save to enable audio generation."

    example_sentence_audio_player.short_description = _("example sentence audio")  # type: ignore[attr-defined]

    class Meta:
        """
        Meta class for the UnitWordRelation model.

        This class defines metadata for the UnitWordRelation model, including verbose names
        for singular and plural forms, and a unique constraint on unit and word.
        """

        verbose_name = _("Unit-Word Relation")
        verbose_name_plural = _("Unit-Word Relations")
        unique_together = ("unit", "word")


class Unit(models.Model):
    """
    Represents a unit in the system, which can be linked to jobs and words.
    """

    released = models.BooleanField(
        default=False, db_index=True, verbose_name=_("released")
    )
    title = models.CharField(max_length=255, verbose_name=_("unit"))
    description = models.CharField(
        max_length=255, blank=True, verbose_name=_("description")
    )
    icon = models.ImageField(
        upload_to=convert_umlaute_images, blank=True, verbose_name=_("icon")
    )
    v1_id = models.IntegerField(null=True, blank=True, editable=False)
    area = models.ForeignKey(
        Area,
        on_delete=models.PROTECT,
        default=default_area_id,
        related_name="units",
        verbose_name=_("area"),
        help_text=_(
            "Units of an area are only visible to the administrators of that "
            "area. A unit can only be assigned to jobs of its own area."
        ),
    )
    jobs = models.ManyToManyField(Job, related_name="units", verbose_name=_("job"))
    words: "models.ManyToManyField[Word, UnitWordRelation]" = models.ManyToManyField(
        Word, through="UnitWordRelation", related_name="units", verbose_name=_("word")
    )
    created_by = models.ForeignKey(
        Group, on_delete=models.SET_NULL, null=True, blank=True, verbose_name=_("group")
    )
    creator_is_admin = models.BooleanField(default=True, verbose_name=_("admin"))
    created_by_user = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name=_("creator"),
        related_name="created_units",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("created at"))
    modified_at = models.DateTimeField(auto_now=True, verbose_name=_("modified at"))

    def image_tag(self) -> SafeString:
        """
        Generates an HTML image tag for the unit's icon.

        Returns:
            str: An HTML <img> tag if an icon exists, otherwise an empty string.
        """
        return get_image_tag(self.icon)

    image_tag.short_description = ""  # type: ignore[attr-defined]

    def list_icon(self) -> SafeString:
        """
        Generates an HTML representation of the unit's icon along with controls
        for adding, replacing, and deleting the icon. This is intended for display
        in list views, such as the Django admin.

        Returns:
            mark_safe: A `mark_safe` string containing the HTML for the icon and its controls.
        """
        image_html = get_image_tag(self.icon, width=75)

        # Add controls for adding, replacing, and deleting the icon
        add_title = _("Add icon")
        upload_title = _("Upload icon")
        delete_title = _("Delete icon")
        controls_html = f"""
        <div class="icon-controls" data-unit-id="{self.id}">
            <button type="button" class="add-icon-btn" style="display: {'none' if self.icon else 'inline-flex'};" title="{add_title}">
                <span class="icon-add">+</span>
            </button>
            <button type="button" class="replace-icon-btn" style="display: {'inline-flex' if self.icon else 'none'};" title="{upload_title}">
                <span class="icon-replace"><i class="fas fa-upload"></i></span>
            </button>
            <button type="button" class="delete-icon-btn" style="display: {'inline-flex' if self.icon else 'none'};" title="{delete_title}">
                <span class="icon-delete">×</span>
            </button>
            <input type="file" class="icon-file-input" style="display: none;" accept="image/*">
        </div>
        """

        return mark_safe(
            f'<div class="unit-icon-container">{image_html}{controls_html}</div>'
        )

    list_icon.short_description = _("Icon")  # type: ignore[attr-defined]

    def __str__(self) -> str:
        """
        Returns a string representation of the Unit, which is its title.

        Returns:
            str: The title of the unit.
        """
        return str(self.title)

    def style_description_field(self) -> SafeString:
        """
        Formats the description field for display, ensuring text wraps and
        has a maximum width. This is useful for displaying descriptions in
        a more readable format in tables or list views.

        Returns:
            str: An HTML div containing the styled description.
        """
        return format_html(
            '<div style="overflow-wrap: break-word; max-width: 150px;" >{}</div>',
            self.description,
        )

    style_description_field.short_description = "description"  # type: ignore[attr-defined]

    class Meta:
        """
        Meta options for the Unit model.
        """

        verbose_name = _("Unit")
        verbose_name_plural = _("Units")

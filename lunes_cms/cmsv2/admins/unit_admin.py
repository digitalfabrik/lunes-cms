from __future__ import absolute_import, annotations, unicode_literals

from datetime import date
from typing import Any, Iterable, TYPE_CHECKING

from django.contrib import admin
from django.contrib.admin.options import IS_POPUP_VAR
from django.contrib.auth.models import Group, User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import QuerySet
from django.forms import ModelForm
from django.forms.models import BaseInlineFormSet
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse
from django.utils.safestring import mark_safe, SafeString
from django.utils.translation import gettext_lazy as _

from lunes_cms.cmsv2.admins.area_content_admin import AreaContentAdmin
from lunes_cms.cmsv2.admins.area_filters import AreaListFilter, JobListFilter
from lunes_cms.cmsv2.areas import (
    move_unit_to_area,
    scope_unit_word_relations,
    scope_units,
    validate_relation_area,
    validate_unit_area,
    validate_unit_jobs,
    visible_jobs,
    visible_unit_word_relations,
)
from lunes_cms.cmsv2.models.unit import Unit, UnitWordRelation
from lunes_cms.cmsv2.models.word import Word
from lunes_cms.cmsv2.notifications import notify_words_added
from lunes_cms.cmsv2.reviews import assign_reviews, may_assign_reviews

if TYPE_CHECKING:
    from django.contrib.admin.options import _FieldGroups
    from django.db.models import ManyToManyField
    from django.forms import BaseFormSet
    from django.utils.functional import _StrOrPromise


class UnitAdminForm(ModelForm):
    """
    Form for the Unit model that keeps a unit inside a single area.
    """

    class Meta:
        """
        Meta class of the unit form
        """

        model = Unit
        fields = "__all__"

    def clean(self) -> dict[str, Any]:
        """
        Reject job assignments and area changes that would mix areas.

        A unit can only be assigned to jobs of its own area, and a unit whose
        words are used in other units as well cannot be moved into another
        area. The area field is read-only for some users (see
        :class:`~lunes_cms.cmsv2.admins.unit_admin.UnitAdmin`), in which case
        the unit keeps its current area.
        """
        super().clean()
        cleaned_data = self.cleaned_data
        area = cleaned_data.get("area", self.instance.area)
        if "area" in self.changed_data:
            try:
                validate_unit_area(self.instance, area)
            except ValidationError as error:
                self.add_error("area", error)
        jobs = cleaned_data.get("jobs")
        if jobs is not None:
            try:
                validate_unit_jobs(jobs, area)
            except ValidationError as error:
                self.add_error("jobs", error)
        return cleaned_data


class UnitWordRelationForm(ModelForm):
    """
    Form for a row of the word inline that adopts words without units.

    A word that is not used in any unit yet, such as one just created from the
    popup of the inline, is moved into the area of the unit instead of being
    rejected. This happens in :meth:`clean`, before
    ``UnitWordRelation.clean()`` compares the areas of the unit and the word.
    """

    def __init__(self, *args: Any, unit: Unit | None = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.unit = unit
        self.word_to_move: Word | None = None

    def clean(self) -> dict[str, Any]:
        super().clean()
        cleaned_data = self.cleaned_data
        word = cleaned_data.get("word")
        if self.unit is None or not word or cleaned_data.get("DELETE"):
            return cleaned_data
        if self.instance.pk and "word" not in self.changed_data:
            return cleaned_data
        other_units = (
            word.units.exclude(pk=self.unit.pk) if self.unit.pk else word.units.all()
        )
        if word.area_id != self.unit.area_id and not other_units.exists():
            word.area = self.unit.area
            self.word_to_move = word
        return cleaned_data


class WordInlineFormSet(BaseInlineFormSet):
    """
    Formset that keeps the words of a unit inside a single area.

    The words of a unit have to belong to the area of that unit, so a word of
    the main app cannot be added to a unit of an area and vice versa. While a
    unit is being added, its rows have no unit yet, so the check cannot be
    left to ``UnitWordRelation.clean()``, which takes over once the unit is
    saved. Words without units are moved into the area of the unit, see
    :class:`UnitWordRelationForm`.
    """

    def get_form_kwargs(self, index: int | None) -> dict[str, Any]:
        return {**super().get_form_kwargs(index), "unit": self.instance}

    def save(self, commit: bool = True) -> list[Any]:
        for form in self.forms:
            word = getattr(form, "word_to_move", None)
            if word is not None:
                Word.objects.filter(pk=word.pk).update(area=word.area)
        return super().save(commit)

    def clean(self) -> None:
        super().clean()
        if self.instance.pk:
            return
        for form in self.forms:
            if not form.cleaned_data or form.cleaned_data.get("DELETE"):
                continue
            word = form.cleaned_data.get("word")
            if word:
                validate_relation_area(self.instance, word)


class WordInline(admin.TabularInline):
    """
    Inline admin for UnitWordRelation model.

    This inline allows editing word relationships directly from the Unit admin page,
    including the ability to add/edit images and audio for each unit-word relation.
    """

    model = UnitWordRelation
    form = UnitWordRelationForm
    formset = WordInlineFormSet
    extra = 1
    autocomplete_fields = ["word"]
    fields = [
        "word",
        "image_with_controls",
        "example_sentence",
        "example_sentence_generate",
        "example_sentence_check_status",
        "example_sentence_audio_player",
    ]
    readonly_fields = [
        "image_with_controls",
        "example_sentence_generate",
        "example_sentence_audio_player",
    ]


class UnitWordRelationAdmin(admin.ModelAdmin):
    """
    Admin for the UnitWordRelation model.

    It only exists to power the autocomplete widget of the review inline on
    the user admin page, so it is hidden from the admin index.
    """

    model = UnitWordRelation
    search_fields = ["word__word", "unit__title"]
    ordering = ["word__word", "unit__title"]
    list_select_related = ["word", "unit"]

    def get_queryset(self, request: HttpRequest) -> QuerySet[UnitWordRelation]:
        """Restrict the relations to the units the user may see"""
        return scope_unit_word_relations(super().get_queryset(request), request.user)

    def has_module_permission(self, request: HttpRequest) -> bool:
        """Determines whether this admin should be shown in the sidebar"""
        return False


class MigratedFilter(admin.SimpleListFilter):
    """
    Admin filter for migration status.

    Allows filtering units by whether they were migrated from v1 or created in v2.
    """

    title = _("migration status")
    parameter_name = "migrated"

    def lookups(
        self, request: HttpRequest, model_admin: admin.ModelAdmin
    ) -> Iterable[tuple[str, "_StrOrPromise"]]:
        """
        Return the filter options.

        Returns:
            list: A list of tuples containing (value, label) pairs for the filter options
        """
        return [
            ("yes", _("Migrated from old data model")),
            ("no", _("Not migrated from old data model")),
        ]

    def queryset(
        self, request: HttpRequest, queryset: QuerySet[Unit]
    ) -> QuerySet[Unit]:
        """
        Filter the queryset based on the selected option.

        Args:
            request: The HTTP request
            queryset: The queryset to filter

        Returns:
            QuerySet: The filtered queryset
        """
        if self.value() == "yes":
            return queryset.filter(v1_id__isnull=False)
        if self.value() == "no":
            return queryset.filter(v1_id__isnull=True)
        return queryset


class UnitAdmin(AreaContentAdmin):
    """
    Admin interface for the Unit model.

    This admin class provides a comprehensive interface for managing units,
    including their attributes, icons, and relationships with words and jobs.
    """

    form = UnitAdminForm
    fields = [
        "title",
        "area",
        "migrated_status",
        "description",
        "icon",
        "image_tag",
        "jobs",
        "created_by",
        "created_by_user",
        "released",
    ]
    readonly_fields = ["created_by", "created_by_user", "image_tag", "migrated_status"]
    inlines = [WordInline]
    search_fields = ["title"]
    list_display = [
        "title",
        "migrated_status",
        "released",
        "list_icon",
        "related_jobs",
        "area",
        "creator_group",
        "created_by_user",
        "created_at_date",
    ]
    list_display_links = ["title"]
    list_filter = [
        "released",
        MigratedFilter,
        ("area", AreaListFilter),
        ("jobs", JobListFilter),
    ]
    list_select_related = ["area", "created_by", "created_by_user"]
    list_per_page = 25
    actions = ["bulk_release", "assign_to_user"]

    class Media:
        """
        Media class for including JavaScript and CSS files in the admin interface.

        This class specifies the static files needed for the unit admin interface,
        particularly for asset management functionality.
        """

        js = [
            "js/csrf.js",
            "js/unit_icon_asset_config.js",
            "js/asset_manager.js",
            "js/generate_example_sentence.js",
        ]
        css = {"all": ["css/asset_manager.css"]}

    def get_queryset(self, request: HttpRequest) -> QuerySet[Unit]:
        """Restrict the units to the area of the user and prefetch their jobs"""
        return scope_units(
            super().get_queryset(request).prefetch_related("jobs"), request.user
        )

    def has_assign_permission(self, request: HttpRequest) -> bool:
        """Whether the user may assign units to other users for review"""
        return may_assign_reviews(request.user)

    def get_fields(self, request: HttpRequest, obj: Unit | None = None) -> _FieldGroups:
        """
        Leave out the jobs and the area when the unit is added from a popup.

        The popup is opened from the job inline, where the relation to the job
        is only saved together with the job, so the unit must not save it too.
        The job also moves the unit into its own area when it is saved, see
        :class:`~lunes_cms.cmsv2.admins.job_admin.UnitJobInlineFormSet`.
        """
        fields = super().get_fields(request, obj)
        if IS_POPUP_VAR in request.GET or IS_POPUP_VAR in request.POST:
            return [field for field in fields if field not in {"jobs", "area"}]
        return fields

    def formfield_for_manytomany(
        self,
        db_field: "ManyToManyField[Any, Any]",
        request: HttpRequest,
        **kwargs: Any,
    ) -> Any:
        """Offer only the jobs the user may see, so no unit escapes its area."""
        if db_field.name == "jobs":
            kwargs["queryset"] = visible_jobs(request.user).order_by("name")
        return super().formfield_for_manytomany(db_field, request, **kwargs)

    def save_formset(
        self,
        request: HttpRequest,
        form: ModelForm[Any],
        formset: BaseInlineFormSet,
        change: bool,
    ) -> None:
        """Tell the experts of the unit about the words added to it"""
        super().save_formset(request, form, formset, change)
        if formset.model is UnitWordRelation:
            notify_words_added(formset.new_objects, added_by=request.user)

    def save_related(
        self,
        request: HttpRequest,
        form: "ModelForm[Unit]",
        formsets: "list[BaseFormSet[Any]]",
        change: bool,
    ) -> None:
        """
        Move the words of a unit along when the unit was moved into another
        area, see :func:`~lunes_cms.cmsv2.areas.move_unit_to_area`.
        """
        super().save_related(request, form, formsets, change)
        if change and "area" in form.changed_data:
            move_unit_to_area(form.instance)

    @admin.action(description=_("Release all selected units"), permissions=["change"])
    def bulk_release(self, request: HttpRequest, queryset: QuerySet[Unit]) -> None:
        """
        Bulk action to release selected units in one go. Available to everybody
        who may change units, limited to the units of their areas.
        """
        if not self.has_change_permission(request):
            raise PermissionDenied

        queryset = scope_units(queryset, request.user)
        units_skipped = queryset.filter(released=True).count()
        released_unit_count = queryset.filter(released=False).update(released=True)

        self.message_user(
            request,
            _(
                "Released %(unit_count)d unit(s). %(units_skipped)d unit(s) were skipped, because they were already released"
            )
            % {
                "unit_count": released_unit_count,
                "units_skipped": units_skipped,
            },
        )

    @admin.action(
        description=_("Assign selected units to user"), permissions=["assign"]
    )
    def assign_to_user(
        self, request: HttpRequest, queryset: QuerySet[Unit]
    ) -> HttpResponse | None:
        """
        Assign every unit-word relation of each selected unit to a chosen user
        for review. Only the units and relations visible to the user are considered.
        """
        queryset = scope_units(queryset, request.user)
        if "apply" not in request.POST:
            return TemplateResponse(
                request,
                "admin/cmsv2/assign_units_to_user.html",
                {
                    **self.admin_site.each_context(request),
                    "opts": self.opts,
                    "objects": queryset,
                    "users": User.objects.order_by("username"),
                    "action": "assign_to_user",
                    "selected_action": queryset.values_list("pk", flat=True),
                    "title": _("Assign selected units to user"),
                },
            )

        reviewer = get_object_or_404(User, pk=request.POST["user"])
        unit_words = visible_unit_word_relations(request.user).filter(unit__in=queryset)
        message = assign_reviews(unit_words, reviewer=reviewer, assigner=request.user)
        self.message_user(request, message)
        return None

    def related_jobs(self, obj: Unit) -> str:
        """
        Get a comma-separated list of job names related to this unit.

        Args:
            obj: The unit object

        Returns:
            str: A comma-separated list of job names
        """
        return ", ".join([job.name for job in obj.jobs.all()])

    related_jobs.short_description = _("jobs")  # type: ignore[attr-defined]

    def creator_group(self, obj: Unit) -> str | Group | None:
        """
        Determine the creator group for display in the admin interface.

        Args:
            obj: The unit object

        Returns:
            str or None: "Admin" if created by an admin, the group name if created by a group,
                         or None if no creator information is available
        """
        if obj.creator_is_admin:
            return "Admin"
        if obj.created_by:
            return obj.created_by
        return None

    creator_group.short_description = _("group")  # type: ignore[attr-defined]

    def created_at_date(self, obj: Unit) -> date:
        """
        Format the created_at timestamp as a date.

        Args:
            obj: The unit object

        Returns:
            date: The date portion of the created_at timestamp
        """
        return obj.created_at.date()

    created_at_date.short_description = _("created at")  # type: ignore[attr-defined]

    def migrated_status(self, obj: Unit) -> SafeString:
        """
        Display a badge indicating whether the unit was migrated from v1 or created in v2.

        Args:
            obj: The unit object

        Returns:
            str: HTML formatted badge showing migration status
        """
        if obj.v1_id is not None:
            return mark_safe(
                '<span style="background-color: #28a745; color: white; padding: 3px 8px; '
                'border-radius: 3px; font-size: 13px; font-weight: 500;">Migrated</span>'
            )
        return mark_safe(
            '<span style="background-color: #007bff; color: white; padding: 3px 8px; '
            'border-radius: 3px; font-size: 13px; font-weight: 500;">New</span>'
        )

    migrated_status.short_description = _("migrated")  # type: ignore[attr-defined]

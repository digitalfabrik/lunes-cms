from __future__ import absolute_import, annotations, unicode_literals

from datetime import date
from typing import Any, TYPE_CHECKING

from django.contrib import admin
from django.db.models import Count, Field, Q, QuerySet
from django.http import HttpRequest
from django.utils.translation import gettext_lazy as _

from ..areas import may_access_area, scope_areas
from ..models import Area, AreaAccessToken, AreaCode

if TYPE_CHECKING:
    # `_FieldGroups` only exists in django-stubs, not at runtime.
    from django.contrib.admin.options import _FieldGroups


class AreaCodeInline(admin.TabularInline):
    """
    Inline admin for the codes of an area.

    The codes are edited together with their area, because they only make sense
    as part of it and are managed by the same people. A code is always typed in
    by the person who hands it out, so the empty row carries no suggestion.
    """

    model = AreaCode
    extra = 1
    fields = ["code", "created_at"]
    readonly_fields = ["created_at"]
    verbose_name = _("code")
    verbose_name_plural = _("codes")

    def has_add_permission(self, request: HttpRequest, obj: Area | None = None) -> bool:
        """
        The main app is free to use without a code, so it must not get one.
        """
        return obj is None or not obj.is_main_app


class AreaAccessTokenInline(admin.TabularInline):
    """
    Inline admin for the access tokens that were handed out for an area.

    Tokens are only ever created by the API when a client redeems a code, so
    the only thing to do here is to look at them and to revoke them.
    """

    model = AreaAccessToken
    extra = 0
    # Tokens are only ever created by the API, and the Jazzmin inline template
    # renders its "add another" row regardless of ``has_add_permission``, so
    # the row is taken away by the formset itself.
    max_num = 0
    can_delete = False
    fields = [
        "token_prefix",
        "code",
        "installation_id",
        "created_at",
        "last_used_at",
        "revoked",
    ]
    readonly_fields = [
        "token_prefix",
        "code",
        "installation_id",
        "created_at",
        "last_used_at",
    ]
    verbose_name = _("access token")
    verbose_name_plural = _("access tokens")

    def has_add_permission(self, request: HttpRequest, obj: Area | None = None) -> bool:
        return False


class AreaAdmin(admin.ModelAdmin):
    """
    Admin interface for the Area model.

    Superusers manage every area. An area's administrators manage that area
    only, and only with the model permission for it (``view_area`` or
    ``change_area``). Everything about it is theirs to edit except its name
    and administrators, which decide who sees its content and stay with the
    superusers, as do creating and deleting areas.
    """

    fields = [
        "name",
        "logo",
        "logo_tag",
        "secondary_logo",
        "secondary_logo_tag",
        "primary_color",
        "learning_color",
        "training_color",
        "landing_page_logo_color",
        "is_landing_page_area",
        "welcome_title",
        "welcome_subtitle",
        "additional_information_title",
        "additional_information",
        "additional_information_url",
        "additional_information_url_label",
        "admins",
    ]
    readonly_fields = ["logo_tag", "secondary_logo_tag"]
    filter_horizontal = ["admins"]
    inlines = [AreaCodeInline, AreaAccessTokenInline]
    search_fields = ["name"]
    ordering = ["name"]
    list_display = [
        "name",
        "administrators",
        "number_jobs",
        "number_codes",
        "number_tokens",
        "created_at_date",
    ]
    list_display_links = ["name"]
    list_per_page = 25

    def formfield_for_dbfield(
        self, db_field: "Field[Any, Any]", request: HttpRequest, **kwargs: Any
    ) -> Any:
        """Stretch the URL field to the full width so a long link is readable at a glance."""
        formfield = super().formfield_for_dbfield(db_field, request, **kwargs)
        if db_field.name == "additional_information_url" and formfield is not None:
            formfield.widget.attrs["style"] = "width: 100%"
        return formfield

    def get_queryset(self, request: HttpRequest) -> QuerySet[Area]:
        """Annotate the counts, and leave an area administrator their own areas."""
        queryset = (
            super()
            .get_queryset(request)
            .annotate(job_count=Count("jobs", distinct=True))
            .annotate(code_count=Count("codes", distinct=True))
            .annotate(
                token_count=Count(
                    "access_tokens",
                    filter=Q(access_tokens__revoked=False),
                    distinct=True,
                )
            )
            .prefetch_related("admins")
        )
        return scope_areas(queryset, request.user)

    def get_fields(self, request: HttpRequest, obj: Area | None = None) -> _FieldGroups:
        """
        Leave out the welcome texts for the main app area.

        The app only loads the texts of areas that were unlocked with a code,
        and the main app has none, so texts set there would never be shown.
        """
        fields = super().get_fields(request, obj)
        if obj is not None and obj.is_main_app:
            return [
                field
                for field in fields
                if field not in ("welcome_title", "welcome_subtitle")
            ]
        return fields

    def get_readonly_fields(
        self, request: HttpRequest, obj: Area | None = None
    ) -> list[str]:
        """
        The name, the administrators and the landing page choice of an area
        are left to superusers.

        The administrators decide who may see and change the content of the
        area, so an area administrator must not be able to hand that out. The
        landing page is shared by all areas, so no single area may claim it.
        """
        readonly_fields = list(super().get_readonly_fields(request, obj))
        if request.user.is_superuser:
            return readonly_fields
        return [*readonly_fields, "name", "admins", "is_landing_page_area"]

    def has_module_permission(self, request: HttpRequest) -> bool:
        return self.has_view_permission(request)

    def has_view_permission(
        self, request: HttpRequest, obj: Area | None = None
    ) -> bool:
        """
        Superusers see every area, area administrators with the permission
        see the areas they administer.
        """
        return super().has_view_permission(request, obj) and may_access_area(
            request.user, obj
        )

    def has_add_permission(self, request: HttpRequest) -> bool:
        return request.user.is_superuser

    def has_change_permission(
        self, request: HttpRequest, obj: Area | None = None
    ) -> bool:
        """
        Superusers change every area, area administrators with the permission
        change the areas they administer.
        """
        return super().has_change_permission(request, obj) and may_access_area(
            request.user, obj
        )

    def has_delete_permission(
        self, request: HttpRequest, obj: Area | None = None
    ) -> bool:
        """
        The main app area must always exist, since new content and clients
        without an access token default to it, so it may not be deleted even
        by a superuser.
        """
        if obj is not None and obj.is_main_app:
            return False
        return request.user.is_superuser

    def administrators(self, obj: Area) -> str:
        """
        Get a comma-separated list of the administrators of this area.

        Args:
            obj: The area object

        Returns:
            str: A comma-separated list of user names
        """
        return ", ".join(user.get_username() for user in obj.admins.all())

    administrators.short_description = _("administrators")  # type: ignore[attr-defined]

    def number_jobs(self, obj: Area) -> int:
        """
        Get the number of jobs that belong to this area, the main app area
        included — it owns its jobs by foreign key like any other area.

        Args:
            obj: The area object

        Returns:
            int: The number of jobs of the area
        """
        return obj.job_count  # type: ignore[attr-defined]

    number_jobs.short_description = _("jobs")  # type: ignore[attr-defined]

    def number_codes(self, obj: Area) -> int:
        """
        Get the number of codes that belong to this area.

        Args:
            obj: The area object

        Returns:
            int: The number of codes of the area
        """
        return obj.code_count  # type: ignore[attr-defined]

    number_codes.short_description = _("codes")  # type: ignore[attr-defined]

    def number_tokens(self, obj: Area) -> int:
        """
        Get the number of clients that currently have access to this area.

        Args:
            obj: The area object

        Returns:
            int: The number of access tokens of the area that are not revoked
        """
        return obj.token_count  # type: ignore[attr-defined]

    number_tokens.short_description = _("clients")  # type: ignore[attr-defined]

    def created_at_date(self, obj: Area) -> date:
        """
        Format the created_at timestamp as a date.

        Args:
            obj: The area object

        Returns:
            date: The date portion of the created_at timestamp
        """
        return obj.created_at.date()

    created_at_date.short_description = _("created at")  # type: ignore[attr-defined]

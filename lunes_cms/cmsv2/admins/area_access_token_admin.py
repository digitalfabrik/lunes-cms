from __future__ import annotations

from django.contrib import admin
from django.db.models import QuerySet
from django.http import HttpRequest

from ..areas import accessible_areas
from ..models import Area, AreaAccessToken


class AreaAccessTokenAdmin(admin.ModelAdmin):
    """Let area administrators inspect and revoke tokens issued by the API."""

    readonly_fields = [
        "token_prefix",
        "area",
        "code",
        "installation_id",
        "created_at",
        "last_used_at",
    ]
    fields = [*readonly_fields, "revoked"]
    list_display = fields
    list_per_page = 25

    def get_queryset(self, request: HttpRequest) -> QuerySet[AreaAccessToken]:
        return (
            super()
            .get_queryset(request)
            .filter(area__in=accessible_areas(request.user))
            .select_related("area", "code")
        )

    def has_module_permission(self, request: HttpRequest) -> bool:
        return self.has_view_permission(request)

    def has_view_permission(
        self, request: HttpRequest, obj: AreaAccessToken | None = None
    ) -> bool:
        area_admin = self.admin_site.get_model_admin(Area)
        area = obj.area if obj else None
        return super().has_view_permission(request, obj) and (
            area_admin.has_view_permission(request, area)
        )

    def has_change_permission(
        self, request: HttpRequest, obj: AreaAccessToken | None = None
    ) -> bool:
        area_admin = self.admin_site.get_model_admin(Area)
        area = obj.area if obj else None
        return super().has_change_permission(request, obj) and (
            area_admin.has_change_permission(request, area)
        )

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_delete_permission(
        self, request: HttpRequest, obj: AreaAccessToken | None = None
    ) -> bool:
        return False

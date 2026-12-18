from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import HttpRequest, JsonResponse
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_POST

from ..areas import visible_units
from ..models import Unit
from ..uploads import clean_upload, invalid_upload, validate_image_upload
from .decorators import require_any_permission_json


@login_required
@require_any_permission_json("cmsv2.change_unit")
@require_POST
def update_unit_icon(request: HttpRequest, unit_id: int) -> JsonResponse:
    """
    Update the icon for a unit.

    Args:
        request: The HTTP request
        unit_id: The ID of the unit to update

    Returns:
        JsonResponse: A response indicating success or failure
    """
    try:
        unit = visible_units(request.user).get(id=unit_id)
    except Unit.DoesNotExist:
        return JsonResponse(
            {"status": "error", "message": _("Unit not found")}, status=404
        )

    action = request.POST.get("action")

    if action in ("add", "replace"):
        try:
            uploaded_file = clean_upload(
                request.FILES.get("icon"), validate_image_upload, _("No icon provided")
            )
        except ValidationError as e:
            return invalid_upload(e)
        unit.icon = uploaded_file
        unit.save()

        return JsonResponse(
            {
                "status": "success",
                "message": _("Icon added successfully"),
                "icon_url": unit.icon.url if unit.icon else None,
            }
        )

    if action == "delete":
        if unit.icon:
            unit.icon.delete()
            unit.icon = None
            unit.save()

            return JsonResponse(
                {"status": "success", "message": _("Icon deleted successfully")}
            )

        return JsonResponse(
            {"status": "error", "message": _("No icon to delete")}, status=400
        )

    return JsonResponse({"status": "error", "message": _("Invalid action")}, status=400)

from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import HttpRequest, JsonResponse
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_POST

from ..areas import visible_jobs
from ..models import Job
from ..uploads import clean_upload, invalid_upload, validate_image_upload
from .decorators import require_any_permission_json


@login_required
@require_any_permission_json("cmsv2.change_job")
@require_POST
def update_job_icon(request: HttpRequest, job_id: int) -> JsonResponse:
    """
    Update the icon for a job.

    Args:
        request: The HTTP request
        job_id: The ID of the job to update

    Returns:
        JsonResponse: A response indicating success or failure
    """
    try:
        job = visible_jobs(request.user).get(id=job_id)
    except Job.DoesNotExist:
        return JsonResponse(
            {"status": "error", "message": _("Job not found")}, status=404
        )

    action = request.POST.get("action")

    if action in ("add", "replace"):
        try:
            uploaded_file = clean_upload(
                request.FILES.get("icon"), validate_image_upload, _("No icon provided")
            )
        except ValidationError as e:
            return invalid_upload(e)
        job.icon = uploaded_file
        job.save()

        return JsonResponse(
            {
                "status": "success",
                "message": _("Icon added successfully"),
                "icon_url": job.icon.url if job.icon else None,
            }
        )

    if action == "delete":
        if job.icon:
            job.icon.delete()
            job.icon = None
            job.save()

            return JsonResponse(
                {"status": "success", "message": _("Icon deleted successfully")}
            )

        return JsonResponse(
            {"status": "error", "message": _("No icon to delete")}, status=400
        )

    return JsonResponse({"status": "error", "message": _("Invalid action")}, status=400)

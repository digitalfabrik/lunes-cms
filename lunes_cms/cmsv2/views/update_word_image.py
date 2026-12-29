from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import HttpRequest, JsonResponse
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_POST

from ..areas import visible_words
from ..models import Word
from ..uploads import clean_upload, invalid_upload, validate_image_upload
from .decorators import require_any_permission_json


@login_required
@require_any_permission_json("cmsv2.change_word")
@require_POST
def update_word_image(request: HttpRequest, word_id: int) -> JsonResponse:
    """
    Update the image for a word.

    Args:
        request: The HTTP request
        word_id: The ID of the word to update

    Returns:
        JsonResponse: A response indicating success or failure
    """
    try:
        word = visible_words(request.user).get(id=word_id)
    except Word.DoesNotExist:
        return JsonResponse(
            {"status": "error", "message": _("Word not found")}, status=404
        )

    action = request.POST.get("action")

    if action in ("add", "replace"):
        try:
            uploaded_file = clean_upload(
                request.FILES.get("image"),
                validate_image_upload,
                _("No image provided"),
            )
        except ValidationError as e:
            return invalid_upload(e)
        word.image = uploaded_file
        word.save()

        return JsonResponse(
            {
                "status": "success",
                "message": _("Image added successfully"),
                "image_url": word.image.url if word.image else None,
            }
        )

    if action == "delete":
        if word.image:
            word.image.delete()
            word.image = None
            word.save()

            return JsonResponse(
                {"status": "success", "message": _("Image deleted successfully")}
            )

        return JsonResponse(
            {"status": "error", "message": _("No image to delete")}, status=400
        )

    return JsonResponse({"status": "error", "message": _("Invalid action")}, status=400)

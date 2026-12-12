from __future__ import annotations

import os

from django.contrib.auth.decorators import login_required
from django.core.files.base import ContentFile
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_POST

from lunes_cms.cmsv2.areas import visible_words
from lunes_cms.cmsv2.models import Word
from lunes_cms.cmsv2.models.static import ImageSource
from lunes_cms.cmsv2.services.image_generation import store_generation_record
from lunes_cms.cmsv2.utils import is_ajax, replace_file, safe_temp_path
from lunes_cms.core import settings

from .decorators import json_not_found, require_any_permission_json


@login_required
@require_any_permission_json("cmsv2.change_word")
@require_POST
def word_store_generated_image_permanently(
    request: HttpRequest, word_id: int
) -> HttpResponse:
    """
    Saves the temporary image to the Word instance's image field.

    For AJAX requests (inline regeneration on the change page) it returns a
    JSON response; otherwise it redirects back to the edit view.
    """

    try:
        word_instance = visible_words(request.user).get(pk=word_id)
    except Word.DoesNotExist:
        if is_ajax(request):
            return json_not_found(_("Word not found"))
        raise Http404 from None
    temp_filename = request.POST.get("temp_filename")

    def failure(message: str, status: int = 400) -> HttpResponse:
        if is_ajax(request):
            return JsonResponse({"status": "error", "message": message}, status=status)
        return redirect("admin:cmsv2_word_change", object_id=word_instance.pk)

    if not temp_filename:
        return failure("No temporary image file provided.")

    temp_filepath = safe_temp_path(settings.TEMP_IMAGE_DIR, temp_filename)
    if not temp_filepath or temp_filepath.endswith(".json"):
        return failure("Temporary image file no longer exists.")

    try:
        with open(temp_filepath, "rb") as f:
            # Keep the temp file's extension: the bytes are OpenAI's own
            # encode, and a wrong suffix would trigger a re-encode on save
            # that strips its provenance markings.
            suffix = os.path.splitext(temp_filepath)[1]
            content_file = ContentFile(
                f.read(), name=f'{word_instance.word.replace(" ", "_")}{suffix}'
            )
            replace_file(word_instance.image, content_file, save=False)
        word_instance.image_prompt, word_instance.image_model = store_generation_record(
            temp_filepath
        )
        word_instance.save(image_source=ImageSource.AI_LABELED)

        os.remove(temp_filepath)

        if is_ajax(request):
            return JsonResponse(
                {
                    "status": "success",
                    "message": _("Image saved successfully."),
                    "image_url": (
                        word_instance.image.url if word_instance.image else None
                    ),
                }
            )
        return redirect("admin:cmsv2_word_change", object_id=word_instance.pk)

    except (ValueError, FileNotFoundError, OSError) as e:
        return failure(f"Error storing generated image: {e}", status=500)

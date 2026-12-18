from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import HttpRequest, JsonResponse
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_POST

from ..areas import visible_words
from ..models import Word
from ..uploads import clean_upload, invalid_upload, validate_audio_file_upload
from ..utils import cache_busted_url, is_not_blank
from .decorators import json_not_found, require_any_permission_json


@login_required
@require_any_permission_json("cmsv2.change_word")
@require_POST
def update_word_example_sentence_audio(
    request: HttpRequest, word_id: int
) -> JsonResponse:
    """
    Upload or delete the audio file of a word's example sentence.

    Args:
        request: The HTTP request
        word_id: The ID of the word to update

    Returns:
        JsonResponse: A response indicating success or failure
    """
    try:
        word = visible_words(request.user).get(id=word_id)
    except Word.DoesNotExist:
        return json_not_found(_("Word not found"))

    action = request.POST.get("action")

    if action in ("add", "replace"):
        try:
            if not is_not_blank(word.example_sentence):
                raise ValidationError(_("The word has no example sentence"))
            uploaded_file = clean_upload(
                request.FILES.get("audio"),
                validate_audio_file_upload,
                _("No audio file provided"),
            )
        except ValidationError as e:
            return invalid_upload(e)
        word.example_sentence_audio = uploaded_file
        word.save()

        return JsonResponse(
            {
                "status": "success",
                "message": _("Audio added successfully"),
                "audio_url": cache_busted_url(word.example_sentence_audio),
            }
        )

    if action == "delete":
        if word.example_sentence_audio:
            word.example_sentence_audio.delete()
            word.example_sentence_audio = None
            word.save()

            return JsonResponse(
                {"status": "success", "message": _("Audio deleted successfully")}
            )

        return JsonResponse(
            {"status": "error", "message": _("No audio file to delete")}, status=400
        )

    return JsonResponse({"status": "error", "message": _("Invalid action")}, status=400)

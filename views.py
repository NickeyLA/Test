import json

from django.core.cache import cache
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.http import require_http_methods
from django.db.models import Prefetch

from .models import (
    AnswerOption,
    Question,
    Survey,
    SurveyVersion,
    UserSurveyAttempt,
    UserSurveyResponse,
)


CACHE_TTL = 7 * 24 * 3600


def _structure_cache_key(version_id: int) -> str:
    return f"ugc:survey_version_structure:{version_id}"


def _build_version_structure(version: SurveyVersion) -> dict:
    questions_qs = (
        Question.objects.filter(survey_version=version)
        .order_by("position", "id")
        .prefetch_related(
            Prefetch(
                "options",
                queryset=AnswerOption.objects.order_by("position", "id"),
            )
        )
    )

    questions = list(questions_qs)
    question_ids = [q.id for q in questions]

    payload = {
        "first_question_id": question_ids[0] if question_ids else None,
        "questions": {},
    }

    for index, question in enumerate(questions):
        options = list(question.options.all())

        payload["questions"][question.id] = {
            "id": question.id,
            "text": question.text,
            "position": question.position,
            "options": [
                {
                    "id": option.id,
                    "text": option.text,
                    "position": option.position,
                }
                for option in options
            ],
            "option_ids": [option.id for option in options],
            "next_question_id": question_ids[index + 1]
            if index + 1 < len(question_ids)
            else None,
        }

    return payload


def _get_version_structure(version: SurveyVersion) -> dict:
    key = _structure_cache_key(version.id)
    structure = cache.get(key)

    if structure is None:
        structure = _build_version_structure(version)
        cache.set(key, structure, CACHE_TTL)

    return structure


def _question_payload(structure: dict, question_id: int) -> dict | None:
    question = structure["questions"].get(question_id)
    if not question:
        return None

    return {
        "question_id": question["id"],
        "text": question["text"],
        "current_step": question["position"],
        "options": question["options"],
    }


def _get_or_create_attempt_locked(user, survey, version, first_question_id):
    attempt, _ = (
        UserSurveyAttempt.objects
        .select_for_update()
        .get_or_create(
            user=user,
            survey=survey,
            survey_version=version,
            defaults={"current_question_id": first_question_id},
        )
    )

    if attempt.current_question_id is None and not attempt.completed_at:
        attempt.current_question_id = first_question_id 
        attempt.save(update_fields=["current_question"])

    return attempt


def _get_or_create_attempt(user, survey, version, first_question_id):
    attempt, _ = UserSurveyAttempt.objects.get_or_create(
        user=user,
        survey=survey,
        survey_version=version,
        defaults={"current_question_id": first_question_id},
    )

    if attempt.current_question_id is None and not attempt.completed_at:
        attempt.current_question_id = first_question_id
        attempt.save(update_fields=["current_question"])

    return attempt


def _get_current_question_id(attempt, first_question_id):
    return attempt.current_question_id or first_question_id


@require_http_methods(["GET", "POST"])
def survey_step_view(request, survey_id: int):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Authentication required"}, status=401)

    survey = get_object_or_404(
        Survey.objects.select_related("published_version"),
        id=survey_id,
        is_active=True,
    )

    version = survey.published_version
    if version is None:
        return JsonResponse({"error": "Survey is not published"}, status=404)

    structure = _get_version_structure(version)
    first_question_id = structure["first_question_id"]

    if first_question_id is None:
        return JsonResponse({"status": "completed"}, status=200)

    if request.method == "GET":
        attempt = _get_or_create_attempt(
            request.user,
            survey,
            version,
            first_question_id,
        )

        if attempt.completed_at:
            return JsonResponse({"status": "completed"}, status=200)

        current_question_id = _get_current_question_id(attempt, first_question_id)

        payload = _question_payload(structure, current_question_id)
        if payload is None:
            return JsonResponse(
                {"error": "Question structure is unavailable"},
                status=409,
            )

        return JsonResponse(payload, status=200)


    try:
        data = json.loads(request.body or b"{}")
    except (json.JSONDecodeError, TypeError):
        data = {}

    if "option_id" not in data:
        return JsonResponse({"error": "option_id is required"}, status=400)

    try:
        option_id = int(data["option_id"])
    except (TypeError, ValueError):
        return JsonResponse({"error": "option_id must be an integer"}, status=400)

    if option_id <= 0:
        return JsonResponse({"error": "option_id must be positive"}, status=400)

    
    next_question_id = None 
    
    with transaction.atomic():
        attempt = _get_or_create_attempt_locked(
            request.user,
            survey,
            version,
            first_question_id,
        )

        if attempt.completed_at:
            return JsonResponse({"status": "completed"}, status=200)

        current_question_id = _get_current_question_id(
            attempt,
            first_question_id,
        )

        if current_question_id is None:
            attempt.completed_at = timezone.now()
            attempt.save(update_fields=["completed_at"])
            return JsonResponse({"status": "completed"}, status=200)

        question_data = structure["questions"].get(current_question_id)
        if question_data is None:
            return JsonResponse(
                {"error": "Current question is unavailable"},
                status=409,
            )

        if option_id not in question_data["option_ids"]:
            return JsonResponse(
                {"error": "Option does not belong to the current question"},
                status=400,
            )

        if UserSurveyResponse.objects.filter(
            attempt=attempt,
            question_id=current_question_id,
        ).exists():
            return JsonResponse(
                {"error": "Question already answered"},
                status=409,
            )

        UserSurveyResponse.objects.create(
            attempt=attempt,
            question_id=current_question_id,
            selected_option_id=option_id,
        )

        next_question_id = question_data["next_question_id"]
        attempt.current_question_id = next_question_id

        update_fields = ["current_question"]

        if next_question_id is None:
            attempt.completed_at = timezone.now()
            update_fields.append("completed_at")

        attempt.save(update_fields=update_fields)

    if next_question_id is None:
        return JsonResponse({"status": "completed"}, status=200)

    payload = _question_payload(structure, next_question_id)
    if payload is None:
        return JsonResponse(
            {"error": "Next question is unavailable"},
            status=409,
        )

    return JsonResponse(payload, status=200)
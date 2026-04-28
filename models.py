from django.conf import settings
from django.db import models


class Survey(models.Model):
    title = models.CharField(max_length=255, db_index=True)
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="created_surveys",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    is_active = models.BooleanField(default=True, db_index=True)
    published_version = models.ForeignKey(
        "SurveyVersion",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        indexes = [
            models.Index(fields=["author", "is_active"]),
            models.Index(fields=["is_active", "created_at"]),
        ]

    def __str__(self):
        return self.title


class SurveyVersion(models.Model):
    survey = models.ForeignKey(Survey, on_delete=models.CASCADE, related_name="versions")
    version_number = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["survey_id", "-version_number", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["survey", "version_number"],
                name="uniq_survey_version_number",
            ),
        ]
        indexes = [
            models.Index(fields=["survey", "version_number"]),
        ]

    def __str__(self):
        return f"{self.survey_id}:v{self.version_number}"


class Question(models.Model):
    survey_version = models.ForeignKey(
        SurveyVersion,
        on_delete=models.PROTECT,
        related_name="questions",
    )
    text = models.TextField()
    position = models.PositiveIntegerField()

    class Meta:
        ordering = ["position", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["survey_version", "position"],
                name="uniq_question_position_per_version",
            ),
        ]
        indexes = [
            models.Index(fields=["survey_version", "position"]),
        ]

    def __str__(self):
        return f"{self.position}. {self.text[:50]}"


class AnswerOption(models.Model):
    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name="options")
    text = models.CharField(max_length=255)
    position = models.PositiveIntegerField()

    class Meta:
        ordering = ["position", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["question", "position"],
                name="uniq_option_position_per_question",
            ),
        ]
        indexes = [
            models.Index(fields=["question", "position"]),
        ]

    def __str__(self):
        return self.text


class UserSurveyAttempt(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    survey = models.ForeignKey(Survey, on_delete=models.PROTECT, related_name="attempts")
    survey_version = models.ForeignKey(
        SurveyVersion,
        on_delete=models.PROTECT,
        related_name="attempts",
    )
    current_question = models.ForeignKey(
        Question,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    started_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    
    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "survey", "survey_version"],
                name="uniq_user_survey_version_attempt",
            ),
        ]
        indexes = [
            models.Index(fields=["user", "survey_version"]),
            models.Index(fields=["survey", "completed_at"]),
            models.Index(fields=["survey_version", "completed_at"]),
        ]

    def __str__(self):
        return f"user={self.user_id}, survey={self.survey_id}, version={self.survey_version_id}"


class UserSurveyResponse(models.Model):
    attempt = models.ForeignKey(
        UserSurveyAttempt,
        on_delete=models.CASCADE,
        related_name="responses",
    )
    question = models.ForeignKey(Question, on_delete=models.PROTECT)
    selected_option = models.ForeignKey(AnswerOption, on_delete=models.PROTECT)
    answered_at = models.DateTimeField(auto_now_add=True)
    # можно добавить поле started_at для статистики по времени прохождения каждого вопроса

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["attempt", "question"],
                name="uniq_response_per_question",
            ),
        ]
        indexes = [
            models.Index(fields=["attempt", "answered_at"]),
            models.Index(fields=["question", "selected_option"]),
            models.Index(fields=["question", "selected_option", "answered_at"]),
        ]

    def __str__(self):
        return f"{self.attempt_id}:{self.question_id}"

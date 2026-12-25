"""The notes table. Its schema changes only by a migration in notes/migrations (makemigrations, then migrate)."""

from django.db import models

from notes.domain import MAX_BODY, MAX_TITLE


class Note(models.Model):
    title = models.CharField(max_length=MAX_TITLE)
    body = models.TextField(blank=True, max_length=MAX_BODY)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["-created_at", "-id"], name="notes_created_idx")]
        constraints = [models.CheckConstraint(condition=~models.Q(title=""), name="notes_title_not_blank")]

    def __str__(self) -> str:
        return self.title

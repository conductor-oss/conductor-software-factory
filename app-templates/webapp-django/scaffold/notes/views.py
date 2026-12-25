"""The notes pages: list and create, detail, and starting a note's digest workflow. HTTP only: the rules are in
notes.domain and the queries in notes.services."""

from django.conf import settings
from django.contrib import messages
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from notes import services
from notes.domain import WorkflowStarter, WorkflowsUnavailable
from notes.forms import NoteForm
from notes.models import Note
from workflow.conductor import ConductorClient


def workflows() -> WorkflowStarter:
    """The Conductor client (tests replace this function)."""
    return ConductorClient(settings.CONDUCTOR_SERVER_URL)


def _note(note_id: int) -> Note:
    try:
        return services.get_note(note_id)
    except Note.DoesNotExist as e:
        raise Http404(f"no note {note_id}") from e


@require_http_methods(["GET", "POST"])
def note_list(request: HttpRequest) -> HttpResponse:
    form = NoteForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        note = services.create_note(form.cleaned_data["title"], form.cleaned_data["body"])
        messages.success(request, f"Saved “{note.title}”.")
        return redirect("notes:detail", note_id=note.pk)
    status = 422 if request.method == "POST" else 200
    return render(request, "notes/note_list.html", {"form": form, "notes": services.recent_notes()}, status=status)


def note_detail(request: HttpRequest, note_id: int) -> HttpResponse:
    context = {"note": _note(note_id), "can_digest": bool(settings.CONDUCTOR_SERVER_URL)}
    return render(request, "notes/note_detail.html", context)


@require_POST
def note_digest(request: HttpRequest, note_id: int) -> HttpResponse:
    note = _note(note_id)
    try:
        workflow_id = services.start_digest(note, workflows())
    except WorkflowsUnavailable as e:
        messages.error(request, f"The digest cannot start: {e}.")
        return render(request, "notes/note_detail.html", {"note": note}, status=503)
    messages.success(request, f"Digest started on Conductor (workflow {workflow_id}).")
    return redirect("notes:detail", note_id=note.pk)

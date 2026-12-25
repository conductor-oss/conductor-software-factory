"""/api/v1/notes: create, list and read notes, and start a note's digest workflow."""

from datetime import datetime
from typing import Any, cast

from flask import Blueprint, current_app, request
from pydantic import BaseModel, ConfigDict, Field
from werkzeug.exceptions import BadRequest

from app.domain.notes import MAX_BODY, MAX_PAGE, MAX_TITLE, Note, NoteService

bp = Blueprint("notes", __name__)


def service() -> NoteService:
    return cast(NoteService, current_app.extensions["notes"])


class NoteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=MAX_TITLE)
    body: str = Field(default="", max_length=MAX_BODY)


class PageQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    limit: int = Field(default=50, ge=1, le=MAX_PAGE)
    offset: int = Field(default=0, ge=0)


class NoteOut(BaseModel):
    id: int
    title: str
    body: str
    created_at: datetime

    @classmethod
    def of(cls, note: Note) -> "NoteOut":
        return cls(id=note.id, title=note.title, body=note.body, created_at=note.created_at)


def _json_body() -> dict[str, Any]:
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise BadRequest("the body is a JSON object")
    return data


@bp.post("/notes")
def create_note() -> tuple[dict[str, Any], int, dict[str, str]]:
    payload = NoteIn.model_validate(_json_body())
    note = service().create(payload.title, payload.body)
    return NoteOut.of(note).model_dump(mode="json"), 201, {"Location": f"/api/v1/notes/{note.id}"}


@bp.get("/notes")
def list_notes() -> dict[str, Any]:
    page = PageQuery.model_validate(request.args.to_dict())
    items = [NoteOut.of(n).model_dump(mode="json") for n in service().page(page.limit, page.offset)]
    return {"items": items, "limit": page.limit, "offset": page.offset}


@bp.get("/notes/<int:note_id>")
def get_note(note_id: int) -> dict[str, Any]:
    return NoteOut.of(service().get(note_id)).model_dump(mode="json")


@bp.post("/notes/<int:note_id>/digest")
def start_digest(note_id: int) -> tuple[dict[str, str], int]:
    return {"workflow_id": service().start_digest(note_id)}, 202

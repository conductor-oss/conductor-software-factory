"""/api/v1/notes: create, list and read notes, and start a note's digest workflow."""

from datetime import datetime
from typing import Annotated, cast

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.domain.notes import MAX_BODY, MAX_PAGE, MAX_TITLE, Note, NoteService

router = APIRouter(prefix="/api/v1", tags=["notes"])


def service(request: Request) -> NoteService:
    return cast(NoteService, request.app.state.notes)


Service = Annotated[NoteService, Depends(service)]


class NoteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=MAX_TITLE)
    body: str = Field(default="", max_length=MAX_BODY)


class NoteOut(BaseModel):
    id: int
    title: str
    body: str
    created_at: datetime

    @classmethod
    def of(cls, note: Note) -> "NoteOut":
        return cls(id=note.id, title=note.title, body=note.body, created_at=note.created_at)


class NotePage(BaseModel):
    items: list[NoteOut]
    limit: int
    offset: int


class DigestOut(BaseModel):
    workflow_id: str


@router.post("/notes", status_code=201)
def create_note(payload: NoteIn, notes: Service, response: Response) -> NoteOut:
    note = notes.create(payload.title, payload.body)
    response.headers["Location"] = f"/api/v1/notes/{note.id}"
    return NoteOut.of(note)


@router.get("/notes")
def list_notes(
    notes: Service,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> NotePage:
    return NotePage(items=[NoteOut.of(n) for n in notes.page(limit, offset)], limit=limit, offset=offset)


@router.get("/notes/{note_id}")
def get_note(note_id: int, notes: Service) -> NoteOut:
    return NoteOut.of(notes.get(note_id))


@router.post("/notes/{note_id}/digest", status_code=202)
def start_digest(note_id: int, notes: Service) -> DigestOut:
    return DigestOut(workflow_id=notes.start_digest(note_id))

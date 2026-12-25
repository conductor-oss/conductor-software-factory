import { Type, type Static } from "@sinclair/typebox";
import type { FastifyInstance } from "fastify";
import { BODY_MAX, LIST_DEFAULT, LIST_MAX, TITLE_MAX, type NoteService } from "../domain/notes.js";
import { Problem } from "../errors.js";

// Transport for /api/v1/notes: schemas, status codes and the call into the domain. No SQL and no rules here; the
// schemas below are both the validation and the OpenAPI document.

const Note = Type.Object({
  id: Type.String({ format: "uuid" }),
  title: Type.String(),
  body: Type.String(),
  createdAt: Type.String({ format: "date-time" }),
});

const CreateNote = Type.Object(
  {
    title: Type.String({ minLength: 1, maxLength: TITLE_MAX }),
    body: Type.String({ maxLength: BODY_MAX, default: "" }),
  },
  { additionalProperties: false },
);

const CreatedNote = Type.Composite([Note, Type.Object({ workflowId: Type.String() })]);
const ListQuery = Type.Object({ limit: Type.Integer({ minimum: 1, maximum: LIST_MAX, default: LIST_DEFAULT }) });
const NoteParams = Type.Object({ id: Type.String({ format: "uuid" }) });

export function noteRoutes(app: FastifyInstance, notes: NoteService): void {
  app.post<{ Body: Static<typeof CreateNote> }>(
    "/api/v1/notes",
    {
      schema: {
        operationId: "createNote",
        tags: ["notes"],
        summary: "Create a note and start its note_published workflow",
        body: CreateNote,
        response: { 201: CreatedNote, 400: Problem },
      },
    },
    async (request, reply) => {
      const { note, workflowId } = await notes.create(request.body);
      return reply.status(201).header("location", `/api/v1/notes/${note.id}`).send({ ...note, workflowId });
    },
  );

  app.get<{ Querystring: Static<typeof ListQuery> }>(
    "/api/v1/notes",
    {
      schema: {
        operationId: "listNotes",
        tags: ["notes"],
        summary: "The newest notes first",
        querystring: ListQuery,
        response: { 200: Type.Object({ items: Type.Array(Note) }), 400: Problem },
      },
    },
    async (request) => ({ items: await notes.list(request.query.limit) }),
  );

  app.get<{ Params: Static<typeof NoteParams> }>(
    "/api/v1/notes/:id",
    {
      schema: {
        operationId: "getNote",
        tags: ["notes"],
        summary: "One note",
        params: NoteParams,
        response: { 200: Note, 400: Problem, 404: Problem },
      },
    },
    async (request) => notes.get(request.params.id),
  );
}

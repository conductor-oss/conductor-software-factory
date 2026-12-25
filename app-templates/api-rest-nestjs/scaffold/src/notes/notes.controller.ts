import { Body, Controller, Get, HttpCode, Param, ParseUUIDPipe, Post, Query } from "@nestjs/common";
import { ApiBadRequestResponse, ApiCreatedResponse, ApiNotFoundResponse, ApiOkResponse, ApiOperation, ApiTags } from "@nestjs/swagger";
import { ProblemDto } from "../common/problem.js";
import { CreateNoteDto } from "./dto/create-note.dto.js";
import { ListNotesQuery } from "./dto/list-notes.query.js";
import { CreatedNoteDto, NoteDto, NoteListDto } from "./dto/note.dto.js";
import { NotesService } from "./notes.service.js";

// Transport for /api/v1/notes: DTOs in, DTOs out, status codes. No SQL and no rules here; the decorators below are
// also the OpenAPI document.
@ApiTags("notes")
@Controller("api/v1/notes")
export class NotesController {
  constructor(private readonly notes: NotesService) {}

  @Post()
  @HttpCode(201)
  @ApiOperation({ operationId: "createNote", summary: "Create a note and start its note_published workflow" })
  @ApiCreatedResponse({ type: CreatedNoteDto })
  @ApiBadRequestResponse({ type: ProblemDto })
  async create(@Body() dto: CreateNoteDto): Promise<CreatedNoteDto> {
    const { note, workflowId } = await this.notes.create({ title: dto.title, body: dto.body ?? "" });
    return { ...note, workflowId };
  }

  @Get()
  @ApiOperation({ operationId: "listNotes", summary: "The newest notes first" })
  @ApiOkResponse({ type: NoteListDto })
  @ApiBadRequestResponse({ type: ProblemDto })
  async list(@Query() query: ListNotesQuery): Promise<NoteListDto> {
    return { items: await this.notes.list(query.limit) };
  }

  @Get(":id")
  @ApiOperation({ operationId: "getNote", summary: "One note" })
  @ApiOkResponse({ type: NoteDto })
  @ApiBadRequestResponse({ type: ProblemDto })
  @ApiNotFoundResponse({ type: ProblemDto })
  async get(@Param("id", new ParseUUIDPipe()) id: string): Promise<NoteDto> {
    return this.notes.get(id);
  }
}

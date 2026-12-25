import { Module } from "@nestjs/common";
import { WorkflowsModule } from "../workflows/workflows.module.js";
import { NotesStore } from "./note.js";
import { NotesController } from "./notes.controller.js";
import { KyselyNotesStore } from "./notes.repository.js";
import { NotesService } from "./notes.service.js";

@Module({
  imports: [WorkflowsModule],
  controllers: [NotesController],
  providers: [NotesService, { provide: NotesStore, useClass: KyselyNotesStore }],
})
export class NotesModule {}

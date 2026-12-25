import { ApiProperty } from "@nestjs/swagger";

export class NoteDto {
  @ApiProperty({ format: "uuid" }) id!: string;
  @ApiProperty() title!: string;
  @ApiProperty() body!: string;
  @ApiProperty({ format: "date-time" }) createdAt!: string;
}

export class CreatedNoteDto extends NoteDto {
  @ApiProperty({ description: "the note_published workflow this note started" }) workflowId!: string;
}

export class NoteListDto {
  @ApiProperty({ type: [NoteDto] }) items!: NoteDto[];
}

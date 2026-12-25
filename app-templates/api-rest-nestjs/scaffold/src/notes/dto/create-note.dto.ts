import { ApiProperty, ApiPropertyOptional } from "@nestjs/swagger";
import { IsNotEmpty, IsOptional, IsString, MaxLength } from "class-validator";
import { BODY_MAX, TITLE_MAX } from "../note.js";

export class CreateNoteDto {
  @ApiProperty({ maxLength: TITLE_MAX, example: "Groceries" })
  @IsString()
  @IsNotEmpty()
  @MaxLength(TITLE_MAX)
  title!: string;

  @ApiPropertyOptional({ maxLength: BODY_MAX, default: "" })
  @IsOptional()
  @IsString()
  @MaxLength(BODY_MAX)
  body?: string;
}

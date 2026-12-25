import { ApiPropertyOptional } from "@nestjs/swagger";
import { Type } from "class-transformer";
import { IsInt, IsOptional, Max, Min } from "class-validator";
import { LIST_DEFAULT, LIST_MAX } from "../note.js";

export class ListNotesQuery {
  @ApiPropertyOptional({ minimum: 1, maximum: LIST_MAX, default: LIST_DEFAULT })
  @IsOptional()
  @Type(() => Number)
  @IsInt()
  @Min(1)
  @Max(LIST_MAX)
  limit: number = LIST_DEFAULT;
}

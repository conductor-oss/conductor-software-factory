import { BadRequestException, HttpException } from "@nestjs/common";
import { ApiProperty, ApiPropertyOptional } from "@nestjs/swagger";
import type { ValidationError } from "class-validator";
import { DomainError, type DomainErrorKind } from "./domain-error.js";

// Every error the API returns is an RFC 9457 problem, made here and nowhere else.

export class FieldErrorDto {
  @ApiProperty() path!: string;
  @ApiProperty() message!: string;
}

export class ProblemDto {
  @ApiProperty({ example: "/problems/not-found" }) type!: string;
  @ApiProperty({ example: "Not Found" }) title!: string;
  @ApiProperty({ example: 404 }) status!: number;
  @ApiProperty() detail!: string;
  @ApiProperty({ example: "/api/v1/notes/0f8c..." }) instance!: string;
  @ApiPropertyOptional({ type: [FieldErrorDto] }) errors?: FieldErrorDto[];
  @ApiPropertyOptional({ description: "health check details, on a 503 from /readyz" }) checks?: Record<string, unknown>;
}

const STATUS: Record<DomainErrorKind, number> = { invalid: 400, "not-found": 404, conflict: 409 };
const TITLES: Record<number, string> = {
  400: "Bad Request",
  404: "Not Found",
  405: "Method Not Allowed",
  409: "Conflict",
  413: "Payload Too Large",
  415: "Unsupported Media Type",
  500: "Internal Server Error",
  503: "Service Unavailable",
};

const isRecord = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
const slug = (title: string) => title.toLowerCase().replace(/[^a-z0-9]+/g, "-");

/** The ValidationPipe's failure, with each field's path and message (ValidationPipe's exceptionFactory). */
export class ValidationFailed extends BadRequestException {
  constructor(readonly errors: FieldErrorDto[]) {
    super({ message: "the request is not valid", errors });
  }
}

export function validationFailed(errors: ValidationError[]): ValidationFailed {
  const flat: FieldErrorDto[] = [];
  const walk = (list: ValidationError[], parent: string) => {
    for (const e of list) {
      const path = `${parent}/${e.property}`;
      for (const message of Object.values(e.constraints ?? {})) flat.push({ path, message });
      walk(e.children ?? [], path);
    }
  };
  walk(errors, "");
  return new ValidationFailed(flat);
}

export function toProblem(exception: unknown, instance: string): ProblemDto {
  const make = (status: number, detail: string, extra: Partial<ProblemDto> = {}): ProblemDto => {
    const title = TITLES[status] ?? (status >= 500 ? "Server Error" : "Client Error");
    return { type: `/problems/${slug(title)}`, title, status, detail, instance, ...extra };
  };
  if (exception instanceof DomainError) return make(STATUS[exception.kind], exception.message);
  if (exception instanceof HttpException) {
    const status = exception.getStatus();
    const body = exception.getResponse();
    const message = typeof body === "string" ? body : isRecord(body) && typeof body.message === "string" ? body.message : exception.message;
    const extra: Partial<ProblemDto> = {};
    if (isRecord(body) && Array.isArray(body.errors)) extra.errors = body.errors as FieldErrorDto[];
    // @nestjs/terminus answers a failed check with its details; they name the dependency that does not answer.
    if (isRecord(body) && isRecord(body.details)) extra.checks = body.details;
    if (status >= 500) return make(status, extra.checks ? "a dependency does not answer" : "the request could not be completed", extra);
    return make(status, message, extra);
  }
  return make(500, "the request could not be completed");
}

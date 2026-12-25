// What the domain can say went wrong, without knowing about HTTP: the error handler (src/errors.ts) maps each kind to
// a status code. A rule that fails throws one of these; anything else that escapes is a 500.
export type DomainErrorKind = "invalid" | "not-found" | "conflict";

export class DomainError extends Error {
  constructor(
    readonly kind: DomainErrorKind,
    message: string,
  ) {
    super(message);
    this.name = "DomainError";
  }
}

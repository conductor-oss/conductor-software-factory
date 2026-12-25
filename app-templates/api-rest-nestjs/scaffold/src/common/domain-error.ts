// What a service can say went wrong, without knowing about HTTP: ProblemFilter maps each kind to a status code.
// A rule that fails throws one of these, never an HttpException; anything else that escapes is a 500.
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

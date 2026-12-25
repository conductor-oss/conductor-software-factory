import { type ArgumentsHost, Catch, type ExceptionFilter, Logger } from "@nestjs/common";
import { HttpAdapterHost } from "@nestjs/core";
import { toProblem } from "./problem.js";

// The one global exception filter: whatever is thrown, the caller gets application/problem+json. A 500's cause goes
// to the log, never to the caller.
@Catch()
export class ProblemFilter implements ExceptionFilter {
  private readonly log = new Logger(ProblemFilter.name);

  constructor(private readonly adapterHost: HttpAdapterHost) {}

  catch(exception: unknown, host: ArgumentsHost): void {
    const { httpAdapter } = this.adapterHost;
    const http = host.switchToHttp();
    const request: unknown = http.getRequest();
    const response: unknown = http.getResponse();
    const problem = toProblem(exception, String(httpAdapter.getRequestUrl(request)));
    if (problem.status >= 500 && !problem.checks) {
      this.log.error(exception instanceof Error ? (exception.stack ?? exception.message) : String(exception));
    }
    httpAdapter.setHeader(response, "content-type", "application/problem+json");
    httpAdapter.reply(response, problem, problem.status);
  }
}

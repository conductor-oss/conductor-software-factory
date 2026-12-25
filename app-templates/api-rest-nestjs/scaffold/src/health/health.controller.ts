import { Controller, Get } from "@nestjs/common";
import { ApiOperation, ApiServiceUnavailableResponse, ApiTags } from "@nestjs/swagger";
import { HealthCheck, HealthCheckService } from "@nestjs/terminus";
import { ProblemDto } from "../common/problem.js";
import { DatabaseHealthIndicator } from "./database.health.js";

@ApiTags("health")
@Controller()
export class HealthController {
  constructor(
    private readonly health: HealthCheckService,
    private readonly database: DatabaseHealthIndicator,
  ) {}

  // Liveness: the process runs and serves HTTP. It checks nothing else, so a database outage never restarts it.
  @Get("healthz")
  @HealthCheck()
  @ApiOperation({ operationId: "health" })
  live() {
    return this.health.check([]);
  }

  // Readiness: send traffic only while the database answers; a 503 problem otherwise.
  @Get("readyz")
  @HealthCheck()
  @ApiOperation({ operationId: "ready" })
  @ApiServiceUnavailableResponse({ type: ProblemDto })
  ready() {
    return this.health.check([() => this.database.isUp()]);
  }
}

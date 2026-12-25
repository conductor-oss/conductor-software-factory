import { Inject, Injectable } from "@nestjs/common";
import { HealthIndicatorService, type HealthIndicatorResult } from "@nestjs/terminus";
import { Kysely, sql } from "kysely";
import { type Database, KYSELY } from "../database/database.js";

// Readiness of the database: up while `select 1` answers.
@Injectable()
export class DatabaseHealthIndicator {
  constructor(
    @Inject(KYSELY) private readonly db: Kysely<Database>,
    private readonly health: HealthIndicatorService,
  ) {}

  async isUp(key = "database"): Promise<HealthIndicatorResult> {
    const indicator = this.health.check(key);
    try {
      await sql`select 1`.execute(this.db);
      return indicator.up();
    } catch (err) {
      return indicator.down({ message: err instanceof Error ? err.message : String(err) });
    }
  }
}

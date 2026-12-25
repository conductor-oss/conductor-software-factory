import { Global, Inject, Module, type OnApplicationShutdown } from "@nestjs/common";
import { ConfigService } from "@nestjs/config";
import { Kysely } from "kysely";
import { databaseTarget, type Env } from "../config/env.js";
import { createKysely, type Database, KYSELY } from "./database.js";

// The one Kysely instance for the app (SQLite under DATA_DIR, or PostgreSQL's pool), closed when the app shuts down.
@Global()
@Module({
  providers: [
    {
      provide: KYSELY,
      inject: [ConfigService],
      useFactory: (config: ConfigService<Env, true>) =>
        createKysely(databaseTarget({ DATABASE_URL: config.get("DATABASE_URL", { infer: true }), DATA_DIR: config.get("DATA_DIR", { infer: true }) })),
    },
  ],
  exports: [KYSELY],
})
export class DatabaseModule implements OnApplicationShutdown {
  constructor(@Inject(KYSELY) private readonly db: Kysely<Database>) {}

  async onApplicationShutdown(): Promise<void> {
    await this.db.destroy();
  }
}

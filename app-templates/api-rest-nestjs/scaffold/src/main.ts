import "reflect-metadata";
import { ConsoleLogger } from "@nestjs/common";
import { ConfigService } from "@nestjs/config";
import { NestFactory } from "@nestjs/core";
import type { Kysely } from "kysely";
import { AppModule } from "./app.module.js";
import { type Env, levelsFrom } from "./config/env.js";
import { type Database, KYSELY } from "./database/database.js";
import { migrateToLatest } from "./database/migrate.js";
import { setupApp } from "./setup.js";

// The HTTP process (`npm start`, `./start.sh`). It applies the migrations not applied yet before it listens, so a new
// database (SQLite under DATA_DIR by default) is created and migrated on the first start with no setup.
const logger = new ConsoleLogger({ json: true });
const app = await NestFactory.create(AppModule, { logger });
const config = app.get<ConfigService<Env, true>>(ConfigService);
logger.setLogLevels(levelsFrom(config.get("LOG_LEVEL", { infer: true })));
for (const name of await migrateToLatest(app.get<Kysely<Database>>(KYSELY))) logger.log(`applied migration ${name}`, "migrate");
setupApp(app);
// On SIGTERM Nest stops taking requests, runs the shutdown hooks (the pool closes) and exits.
app.enableShutdownHooks();
await app.listen(config.get("API_PORT", { infer: true }), config.get("HOST", { infer: true }));

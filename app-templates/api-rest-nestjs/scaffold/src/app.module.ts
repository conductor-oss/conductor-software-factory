import { Module } from "@nestjs/common";
import { ConfigModule } from "@nestjs/config";
import { validateEnv } from "./config/env.js";
import { DatabaseModule } from "./database/database.module.js";
import { HealthModule } from "./health/health.module.js";
import { NotesModule } from "./notes/notes.module.js";
import { WorkflowsModule } from "./workflows/workflows.module.js";

@Module({
  imports: [
    // The environment only (no .env file is read by the app: the shell or the platform provides it), checked
    // against src/config/env.ts before anything else starts.
    ConfigModule.forRoot({ isGlobal: true, ignoreEnvFile: true, validate: validateEnv }),
    DatabaseModule,
    WorkflowsModule,
    NotesModule,
    HealthModule,
  ],
})
export class AppModule {}

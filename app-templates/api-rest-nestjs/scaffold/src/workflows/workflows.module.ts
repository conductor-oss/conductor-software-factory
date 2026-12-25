import { Module } from "@nestjs/common";
import { ConfigService } from "@nestjs/config";
import { conductorSettings, type Env } from "../config/env.js";
import { CONDUCTOR_CLIENT, ConductorWorkflowStarter, conductorClient } from "./conductor.js";
import { WorkflowStarter } from "./workflow-starter.js";

@Module({
  providers: [
    {
      provide: CONDUCTOR_CLIENT,
      inject: [ConfigService],
      useFactory: (config: ConfigService<Env, true>) =>
        conductorClient(
          conductorSettings({
            CONDUCTOR_SERVER_URL: config.get("CONDUCTOR_SERVER_URL", { infer: true }),
            CONDUCTOR_AUTH_KEY: config.get("CONDUCTOR_AUTH_KEY", { infer: true }),
            CONDUCTOR_AUTH_SECRET: config.get("CONDUCTOR_AUTH_SECRET", { infer: true }),
          }),
        ),
    },
    { provide: WorkflowStarter, useClass: ConductorWorkflowStarter },
  ],
  exports: [WorkflowStarter],
})
export class WorkflowsModule {}

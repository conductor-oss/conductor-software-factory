import { type INestApplication, ValidationPipe } from "@nestjs/common";
import { HttpAdapterHost } from "@nestjs/core";
import { DocumentBuilder, type OpenAPIObject, SwaggerModule } from "@nestjs/swagger";
import { ProblemFilter } from "./common/problem.filter.js";
import { validationFailed } from "./common/problem.js";

// What every instance of the app gets, the real one (main.ts) and the tests' alike: one ValidationPipe, one problem
// filter, the OpenAPI document generated from the controllers (GET /openapi.json, UI at /docs).
export function setupApp(app: INestApplication): OpenAPIObject {
  app.useGlobalPipes(
    new ValidationPipe({ whitelist: true, forbidNonWhitelisted: true, transform: true, exceptionFactory: validationFailed }),
  );
  app.useGlobalFilters(new ProblemFilter(app.get(HttpAdapterHost)));
  const document = SwaggerModule.createDocument(app, new DocumentBuilder().setTitle("API").setVersion("0.1.0").build());
  SwaggerModule.setup("docs", app, document, { jsonDocumentUrl: "openapi.json" });
  return document;
}

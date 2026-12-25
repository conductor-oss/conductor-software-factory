# The API image: built with Maven on JDK 21, run on a JRE 21 as a non-root user (docker compose builds it from api/).
FROM maven:3.9.11-eclipse-temurin-21 AS build
WORKDIR /src
COPY pom.xml .
RUN mvn -B -q dependency:go-offline
COPY src src
RUN mvn -B -q -DskipTests package

FROM eclipse-temurin:21-jre
RUN useradd --system --uid 10001 app && mkdir -p /data && chown 10001 /data
COPY --from=build /src/target/app-0.1.0.jar /app/app.jar
# SQLite in /data when DATABASE_URL is not set (docker compose sets it to PostgreSQL).
ENV API_PORT=18201 DATA_DIR=/data
USER 10001
EXPOSE 18201
ENTRYPOINT ["java", "-jar", "/app/app.jar"]

# Build: install every dependency, compile src/ to dist/ with tsc (decorator metadata included).
FROM node:24.11.1-alpine AS build
WORKDIR /app
COPY package.json package-lock.json* ./
RUN if [ -f package-lock.json ]; then npm ci --no-audit --no-fund; else npm install --no-audit --no-fund; fi
COPY tsconfig.json tsconfig.build.json ./
COPY src ./src
RUN npm run build

# Run: production dependencies only, as the unprivileged `node` user. With no DATABASE_URL the data is SQLite in
# /app/data (a volume); docker-compose.yml sets DATABASE_URL to its PostgreSQL.
FROM node:24.11.1-alpine
ENV NODE_ENV=production API_PORT=18190 HOST=0.0.0.0 DATA_DIR=/app/data
WORKDIR /app
COPY package.json package-lock.json* ./
RUN if [ -f package-lock.json ]; then npm ci --omit=dev --no-audit --no-fund; else npm install --omit=dev --no-audit --no-fund; fi \
  && npm cache clean --force && mkdir -p /app/data && chown node:node /app/data
COPY --from=build /app/dist ./dist
COPY workflows ./workflows
USER node
VOLUME ["/app/data"]
EXPOSE 18190
# The process applies pending migrations before it listens. The same image runs migrations
# (`node dist/database/migrate.js`) and the worker (`node dist/workflows/worker.js`).
CMD ["node", "--enable-source-maps", "dist/main.js"]

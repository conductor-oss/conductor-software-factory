# Two images from one file: `docker build --target web .` (the Next.js server, the default) and `--target worker .`
# (the Conductor worker). Both run as the unprivileged `node` user. With no DATABASE_URL the server keeps its data in
# SQLite under /app/data (mount a volume there); docker compose sets DATABASE_URL to its PostgreSQL.
FROM node:24.11.1-alpine AS deps
WORKDIR /app
COPY package.json package-lock.json* .npmrc ./
RUN if [ -f package-lock.json ]; then npm ci --no-audit --no-fund; else npm install --no-audit --no-fund; fi

FROM node:24.11.1-alpine AS build
WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY . .
ENV NEXT_TELEMETRY_DISABLED=1
RUN npm run build

FROM node:24.11.1-alpine AS worker
WORKDIR /app
ENV NODE_ENV=production
COPY --from=deps --chown=node:node /app/node_modules ./node_modules
COPY --chown=node:node . .
USER node
CMD ["npm", "run", "worker"]

FROM node:24.11.1-alpine AS web
WORKDIR /app
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=18130 HOSTNAME=0.0.0.0 DATA_DIR=/app/data
COPY --from=build --chown=node:node /app/.next/standalone ./
COPY --from=build --chown=node:node /app/.next/static ./.next/static
# The server applies these when it starts (src/instrumentation.ts).
COPY --from=build --chown=node:node /app/migrations ./migrations
RUN mkdir -p /app/data && chown node:node /app/data
USER node
EXPOSE 18130
CMD ["node", "server.js"]

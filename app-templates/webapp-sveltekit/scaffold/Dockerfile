# Two images from one file: `docker build --target web .` (the SvelteKit server, adapter-node) and
# `--target worker .` (the Conductor worker). Both run as the unprivileged `node` user. The web server applies the
# migrations when it starts (DATABASE_URL: PostgreSQL; with none, SQLite in $DATA_DIR).
FROM node:24.11.1-alpine AS deps
WORKDIR /app
COPY package.json package-lock.json* .npmrc ./
RUN if [ -f package-lock.json ]; then npm ci --no-audit --no-fund --ignore-scripts; else npm install --no-audit --no-fund --ignore-scripts; fi

FROM node:24.11.1-alpine AS build
WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npx svelte-kit sync && npm run build && npm prune --omit=dev

FROM node:24.11.1-alpine AS worker
WORKDIR /app
ENV NODE_ENV=production
COPY --from=deps --chown=node:node /app/node_modules ./node_modules
COPY --chown=node:node . .
USER node
CMD ["node_modules/.bin/tsx", "src/workers/summarize-note.ts"]

FROM node:24.11.1-alpine AS web
WORKDIR /app
ENV NODE_ENV=production PORT=18150 HOST=0.0.0.0 DATA_DIR=/app/data
COPY --from=build --chown=node:node /app/build ./build
COPY --from=build --chown=node:node /app/node_modules ./node_modules
COPY --from=build --chown=node:node /app/package.json ./
COPY --from=build --chown=node:node /app/migrations ./migrations
RUN mkdir -p /app/data && chown node:node /app/data
USER node
EXPOSE 18150
CMD ["node", "build"]

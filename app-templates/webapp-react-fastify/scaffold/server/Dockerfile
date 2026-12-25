# The API. Build from the repository root (npm workspaces): docker build -f server/Dockerfile .
FROM node:24.11.1-alpine AS deps
WORKDIR /app
COPY package.json package-lock.json* ./
COPY server/package.json server/
COPY web/package.json web/
RUN if [ -f package-lock.json ]; then npm ci --no-audit --no-fund --workspace server; \
    else npm install --no-audit --no-fund --workspace server; fi

FROM deps AS build
COPY server/ server/
RUN npm run build --workspace server

FROM node:24.11.1-alpine AS prod-deps
WORKDIR /app
COPY package.json package-lock.json* ./
COPY server/package.json server/
COPY web/package.json web/
RUN if [ -f package-lock.json ]; then npm ci --no-audit --no-fund --omit=dev --workspace server; \
    else npm install --no-audit --no-fund --omit=dev --workspace server; fi

FROM node:24.11.1-alpine
ENV NODE_ENV=production API_PORT=18100 DATA_DIR=/app/data
WORKDIR /app
COPY --from=prod-deps /app/node_modules node_modules
COPY --from=build /app/server/dist server/dist
COPY server/migrations server/migrations
COPY server/package.json server/
COPY workflows workflows
RUN mkdir -p /app/data && chown node:node /app/data
USER node
EXPOSE 18100
CMD ["node", "server/dist/index.js"]

# The front end: built with Node, served by an unprivileged nginx (non-root) that sends /api to the API.
# Build from the repository root (npm workspaces): docker build -f web/Dockerfile .
FROM node:24.11.1-alpine AS build
WORKDIR /app
COPY package.json package-lock.json* ./
COPY server/package.json server/
COPY web/package.json web/
RUN if [ -f package-lock.json ]; then npm ci --no-audit --no-fund --workspace web; \
    else npm install --no-audit --no-fund --workspace web; fi
COPY web/ web/
RUN npm run build --workspace web

FROM nginxinc/nginx-unprivileged:1.29.3-alpine
# API_URL: where nginx sends /api (the compose service by default).
ENV API_URL=http://api:18100 WEB_PORT=18120
COPY web/nginx.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /app/web/dist /usr/share/nginx/html
EXPOSE 18120

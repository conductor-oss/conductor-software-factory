# The front end's image: built with Node 22, served by nginx as a non-root user on an unprivileged port. nginx serves
# the built files and proxies /api and /actuator to the API (API_UPSTREAM; docker compose's `api` service by default).
FROM node:22.22.0-alpine AS build
WORKDIR /web
COPY package*.json ./
RUN if [ -f package-lock.json ]; then npm ci --no-audit --no-fund; else npm install --no-audit --no-fund; fi
COPY . .
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.29.3-alpine
ENV API_UPSTREAM=http://api:18201 WEB_PORT=18200
COPY nginx.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /web/dist /usr/share/nginx/html
USER 101
EXPOSE 18200

# Build: install the exact pins from the lockfile, type-check and build the front end.
FROM node:22.23.5-slim AS build
WORKDIR /web
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund --loglevel=error
COPY . .
RUN npm run build

# Run: nginx as a user with no privileges, serving the build and sending the API's paths to API_URL.
FROM nginxinc/nginx-unprivileged:1.27.5-alpine
COPY nginx.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /web/dist /usr/share/nginx/html
ENV API_URL=http://api:18171
USER 101
EXPOSE 18170

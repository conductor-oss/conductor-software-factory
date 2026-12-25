# Build the front end with Node, serve the static build with nginx as a non-root user (nginx-unprivileged, uid 101).
FROM node:22.23.4-alpine3.23 AS build
WORKDIR /web
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.31.7-alpine3.24
COPY nginx/default.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /web/dist /usr/share/nginx/html
ENV API_URL=http://api:18100
USER 101
EXPOSE 18120

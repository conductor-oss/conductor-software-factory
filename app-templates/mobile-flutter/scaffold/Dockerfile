# Build the app's web build with the Flutter SDK (pinned by its release tag, fetched for this machine's architecture),
# then serve it with nginx as a non-root user (nginx-unprivileged, uid 101).
FROM debian:bookworm-20261104-slim AS build
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl git unzip xz-utils \
    && rm -rf /var/lib/apt/lists/* && useradd -m build
USER build
ARG FLUTTER_VERSION=3.50.1
RUN git clone --depth 1 --branch "$FLUTTER_VERSION" https://github.com/flutter/flutter.git /home/build/flutter
ENV PATH=/home/build/flutter/bin:$PATH
RUN flutter config --no-analytics --no-cli-animations && flutter precache --web
WORKDIR /home/build/app
COPY --chown=build pubspec.yaml pubspec.lock* ./
RUN flutter pub get
COPY --chown=build . .
ARG API_BASE_URL=http://localhost:18100
RUN flutter build web --release --dart-define=API_BASE_URL="$API_BASE_URL"

FROM nginxinc/nginx-unprivileged:1.31.7-alpine3.24
COPY nginx/default.conf /etc/nginx/conf.d/default.conf
COPY --from=build /home/build/app/build/web /usr/share/nginx/html
USER 101
EXPOSE 18150

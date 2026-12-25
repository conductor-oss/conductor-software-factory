# Build with the Go toolchain, run as a non-root user on a static base with nothing else in it. The SQLite driver is
# pure Go, so the binary is static (CGO_ENABLED=0). Its data is SQLite in /data unless DATABASE_URL names PostgreSQL
# (docker-compose.yml does).
FROM golang:1.25.3-bookworm AS build
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY . .
RUN CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /out/server ./cmd/server && mkdir -p /out/data

FROM gcr.io/distroless/static-debian12:nonroot
COPY --from=build /out/server /server
COPY --from=build --chown=65532:65532 /out/data /data
ENV API_PORT=18100 DATA_DIR=/data
USER nonroot:nonroot
EXPOSE 18100
ENTRYPOINT ["/server"]

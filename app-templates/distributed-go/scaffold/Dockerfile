# Build the node with the Go toolchain, run it as a non-root user on a static base with nothing else in it.
FROM golang:1.25.3-bookworm AS build
WORKDIR /src
COPY go.mod ./
RUN go mod download
COPY . .
RUN CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /out/node ./cmd/node

FROM gcr.io/distroless/static-debian12:nonroot
COPY --from=build /out/node /node
ENV NODE_ADDR=:18300
USER nonroot:nonroot
EXPOSE 18300
ENTRYPOINT ["/node"]

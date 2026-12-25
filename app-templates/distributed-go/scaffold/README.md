# Store

A distributed data store in Go. Its guarantees are in `docs/DESIGN.md`.

## Run locally

    ./start.sh          # builds the node and starts a three-node cluster in the background:
                        #   READY n1 http://127.0.0.1:18301/healthz
                        #   READY n2 http://127.0.0.1:18302/healthz
                        #   READY n3 http://127.0.0.1:18303/healthz
    ./stop.sh           # stops every node
    ./start.sh --help   # every variable it reads

    curl -X PUT --data 1 127.0.0.1:18301/kv/a && curl 127.0.0.1:18301/kv/a
    curl 127.0.0.1:18301/metrics

Each node's port is a variable, `N1_PORT`, `N2_PORT` and `N3_PORT` (18301-18303); set them in the environment or in
`.env` (`cp .env.example .env`). start.sh gives each node `NODE_ID`, `NODE_ADDR` and `NODE_PEERS` (every node's
address). The logs are `.run/n1.log`, `.run/n2.log` and `.run/n3.log`. There is no database to set up: the store is
the system itself (`internal/storage`).

`docker compose up --build` runs the same cluster in containers, on the same host ports.

## Test

    sh scripts/check.sh     # go vet and go test -race (what CI runs)

## Configure

Every setting is an environment variable, listed in `.env.example`.

## Build an image

    docker build -t store .   # non-root, distroless

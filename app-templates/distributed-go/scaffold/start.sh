#!/usr/bin/env bash
# Starts a three-node local cluster in the background, each node on its own port (N1_PORT, N2_PORT, N3_PORT), and
# prints `READY <node> <url>` for each once it answers; ./stop.sh stops them all. Each node is told its id, its own
# address and every node's address (NODE_ID, NODE_ADDR, NODE_PEERS). The store is the system itself (its own engine,
# internal/storage): there is no database to set up.
set -euo pipefail
cd "$(dirname "$0")"; . scripts/launch.sh
[ "${1:-}" = "--help" ] && { launch_help; exit 0; }
launch_env
command -v go >/dev/null 2>&1 || { echo "Go 1.24 or later is needed to build the node (https://go.dev/dl)" >&2; exit 1; }
export N1_PORT="${N1_PORT:-18301}" N2_PORT="${N2_PORT:-18302}" N3_PORT="${N3_PORT:-18303}"
nodes=(n1 n2 n3)
ports=("$N1_PORT" "$N2_PORT" "$N3_PORT")
peers="127.0.0.1:$N1_PORT,127.0.0.1:$N2_PORT,127.0.0.1:$N3_PORT"
for i in 0 1 2; do
  launch_running "${nodes[$i]}" || launch_port "N$((i + 1))_PORT" "${ports[$i]}"
done
go build -o "$RUN_DIR/bin/node" ./cmd/node
for i in 0 1 2; do
  launch_part "${nodes[$i]}" "http://127.0.0.1:${ports[$i]}/healthz" \
    env NODE_ID="${nodes[$i]}" NODE_ADDR="127.0.0.1:${ports[$i]}" NODE_PEERS="$peers" "$RUN_DIR/bin/node"
done

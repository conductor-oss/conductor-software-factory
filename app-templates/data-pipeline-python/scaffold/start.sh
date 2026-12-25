#!/usr/bin/env bash
# Starts the pipeline locally (./start.sh --help lists the variables; ./stop.sh stops it all):
# 1. installs from the pins the first time (uv sync);
# 2. runs the pipeline once on the bundled sample (sample/orders_<PIPELINE_SAMPLE_DATE>.csv) and prints
#    `DONE pipeline <partition>`; its log is .run/run.log, its result .run/run.json;
# 3. starts the status page and prints `READY status <url>`;
# 4. with CONDUCTOR_SERVER_URL set, registers the workflow and starts the workers (.run/workers.log).
set -euo pipefail
cd "$(dirname "$0")"; . scripts/launch.sh
[ "${1:-}" = "--help" ] && { launch_help; exit 0; }
launch_env
export PIPELINE_SOURCE_DIR="${PIPELINE_SOURCE_DIR:-sample}" PIPELINE_SAMPLE_DATE="${PIPELINE_SAMPLE_DATE:-2026-01-15}"
if launch_running status; then export STATUS_PORT="${STATUS_PORT:-18140}"; else launch_port STATUS_PORT 18140; fi

uv sync --quiet

if launch_running run; then
  echo "a run is already in progress (pid $(cat "$RUN_DIR/run.pid")); ./stop.sh stops it" >&2
  exit 1
fi
# The run in its own process group, so ./stop.sh can stop a run in progress.
set -m
( exec .venv/bin/python -m pipeline.run --date "$PIPELINE_SAMPLE_DATE" ) >"$RUN_DIR/run.json" 2>"$RUN_DIR/run.log" &
pid=$!
set +m
echo "$pid" > "$RUN_DIR/run.pid"
if ! wait "$pid"; then
  rm -f "$RUN_DIR/run.pid"
  echo "the pipeline run did not finish (it failed, or ./stop.sh stopped it); the end of $RUN_DIR/run.log:" >&2
  tail -n 40 "$RUN_DIR/run.log" >&2
  exit 1
fi
rm -f "$RUN_DIR/run.pid"
partition="$(.venv/bin/python -c 'import json, sys; print(json.load(open(sys.argv[1]))["partition"])' "$RUN_DIR/run.json")"
echo "DONE pipeline $partition"

launch_part status "http://127.0.0.1:$STATUS_PORT/" env STATUS_HOST=127.0.0.1 .venv/bin/python -m pipeline.status

if [ -n "${CONDUCTOR_SERVER_URL:-}" ]; then
  sh scripts/register.sh || echo "could not register on $CONDUCTOR_SERVER_URL (above); the workers start anyway" >&2
  if launch_running workers; then
    echo "workers already running (pid $(cat "$RUN_DIR/workers.pid"))"
  else
    set -m
    ( exec .venv/bin/python -m pipeline.main ) >>"$RUN_DIR/workers.log" 2>&1 &
    echo "$!" > "$RUN_DIR/workers.pid"
    set +m
    echo "workers polling $CONDUCTOR_SERVER_URL (log $RUN_DIR/workers.log); a run: .venv/bin/python -m pipeline.conductor --date YYYY-MM-DD"
  fi
else
  echo "CONDUCTOR_SERVER_URL is not set: the run above ran locally and no workers were started; set it to register the workflow and start them"
fi

#!/usr/bin/env bash
# Starts the pipeline locally (./start.sh --help lists the variables; ./stop.sh stops it all):
# 1. installs from the pins the first time (uv sync);
# 2. runs the pipeline once on the bundled sample (configs/pipeline.yaml: tests/fixtures/customers*.csv): prepare,
#    features, train, evaluate, the gate, register, predict; prints `DONE pipeline <predictions partition>`; its log
#    is .run/run.log, its result .run/run.json. MLflow keeps its runs in SQLite in DATA_DIR (or DATABASE_URL);
# 3. starts the status page and prints `READY status <url>`;
# 4. with CONDUCTOR_SERVER_URL set, registers the workflow and starts the workers (.run/workers.log).
set -euo pipefail
cd "$(dirname "$0")"; . scripts/launch.sh
[ "${1:-}" = "--help" ] && { launch_help; exit 0; }
launch_env
export ML_SAMPLE_DATE="${ML_SAMPLE_DATE:-2026-01-15}"
if launch_running status; then export STATUS_PORT="${STATUS_PORT:-18150}"; else launch_port STATUS_PORT 18150; fi

uv sync --quiet

if launch_running run; then
  echo "a run is already in progress (pid $(cat "$RUN_DIR/run.pid")); ./stop.sh stops it" >&2
  exit 1
fi
# The run in its own process group, so ./stop.sh can stop a run in progress.
set -m
( exec .venv/bin/python -m mlpipeline.run --date "$ML_SAMPLE_DATE" ) >"$RUN_DIR/run.json" 2>"$RUN_DIR/run.log" &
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
# The predictions partition; with no champion yet (no model met the gate) there is none, and the result is the output.
out="$(.venv/bin/python -c '
import json, sys
r = json.load(open(sys.argv[1]))
why = "; ".join(r["reasons"]) or "every threshold met"
print("gate: " + r["decision"] + " (" + why + ")", file=sys.stderr)
print(r["predictions"].get("partition") or sys.argv[1])' "$RUN_DIR/run.json")"
echo "DONE pipeline $out"

launch_part status "http://127.0.0.1:$STATUS_PORT/" env STATUS_HOST=127.0.0.1 .venv/bin/python -m mlpipeline.status

if [ -n "${CONDUCTOR_SERVER_URL:-}" ]; then
  sh scripts/register.sh || echo "could not register on $CONDUCTOR_SERVER_URL (above); the workers start anyway" >&2
  if launch_running workers; then
    echo "workers already running (pid $(cat "$RUN_DIR/workers.pid"))"
  else
    set -m
    ( exec .venv/bin/python -m mlpipeline.main ) >>"$RUN_DIR/workers.log" 2>&1 &
    echo "$!" > "$RUN_DIR/workers.pid"
    set +m
    echo "workers polling $CONDUCTOR_SERVER_URL (log $RUN_DIR/workers.log); a run: .venv/bin/python -m mlpipeline.conductor --date YYYY-MM-DD"
  fi
else
  echo "CONDUCTOR_SERVER_URL is not set: the run above ran locally and no workers were started; set it to register the workflow and start them"
fi

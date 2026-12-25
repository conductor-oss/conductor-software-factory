#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "$0")" && pwd)
case "${1:-}" in
  --help|-h) echo 'Usage: ./start_workers.sh'; exit 0 ;;
  "") ;;
  *) echo 'Usage: ./start_workers.sh' >&2; exit 2 ;;
esac
if [[ ! -x "$root/workers/.venv/bin/python" ]]; then "$root/run.sh" setup; fi
exec "$root/workers/run_workers.sh"

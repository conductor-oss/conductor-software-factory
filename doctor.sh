#!/usr/bin/env bash
# Check the launcher's shell before bootstrapping Python or starting services.
set -u
cd "$(dirname "${BASH_SOURCE[0]}")" || exit 1
docker_need=optional
configured=false
for arg in "$@"; do
  case "$arg" in
    --docker) docker_need=required ;;
    --configured) configured=true ;;
    -h|--help)
      echo 'Usage: ./doctor.sh [--docker] [--configured]'
      echo '  --docker      Require Docker CLI, engine and Compose.'
      echo '  --configured  Initialize the factory home and load trusted settings as run.sh does.'
      exit 0 ;;
    *) echo "Unknown option. Try ./doctor.sh --help" >&2; exit 2 ;;
  esac
done

. ./scripts/conductor_env.sh
if "$configured"; then
  load_harness_environment "$PWD/.env" >/dev/null 2>&1 || {
    echo 'Cannot load factory settings. Check home permissions and Conductor credentials (SETUP.md).' >&2
    exit 1
  }
else
  resolve_docker_path
fi

failures=0
row() { printf '%-16s %-9s %-8s %s\n' "$1" "$2" "$3" "$4"; }
issue() {
  local state=WARN
  if [[ $2 == required ]]; then
    state=FAIL
    failures=$((failures + 1))
  fi
  row "$1" "$2" "$state" "$3"
}

# Only print a version number. Some CLIs include credentials or URLs in errors.
tool() {
  local name=$1 need=$2 path output version=''
  shift 2
  if ! path=$(type -P "$name"); then
    issue "$name" "$need" "Missing from PATH"
  elif [[ $# == 0 ]]; then
    row "$name" "$need" FOUND "$path"
  elif ! output=$("$path" "$@" 2>&1); then
    issue "$name" "$need" "$path failed ($*)"
  else
    if [[ $output =~ ([0-9]+([.][0-9]+)+) ]]; then version=${BASH_REMATCH[1]}; fi
    if [[ $name == java && ( -z $version || ${version%%.*} -lt 25 ) ]]; then
      issue java "$need" "$version $path (local Conductor needs Java 25+)"
    else
      row "$name" "$need" OK "$version $path"
    fi
  fi
}

echo "Launcher shell (factory settings loaded: $configured)"
row CHECK NEED RESULT 'VERSION / PATH OR ACTION'
for name in bash git make curl jq uv node npm conductor; do
  tool "$name" required --version
done
java_need=optional
case "${CONDUCTOR_SERVER_URL:-http://localhost:8080/api}" in
  http://localhost:*|http://127.0.0.1:*)
    if [[ ${CONDUCTOR_BACKEND:-sqlite} == postgres ]]; then
      docker_need=required
    else
      java_need=required
    fi ;;
esac
tool java "$java_need" -version
pg_need=optional
if [[ ${FACTORY_STORAGE:-sqlite} == postgres && -z ${FACTORY_PG_DSN:-}${SWARM_BLACKBOARD_PG_DSN:-} ]]; then
  pg_need=required
fi
tool psql "$pg_need" --version
tool createdb "$pg_need" --version

echo
echo 'Containers'
tool docker "$docker_need" --version
if type -P docker >/dev/null; then
  if [[ -n ${DOCKER_CONTEXT:-} ]]; then
    row 'Docker target' info ENV 'DOCKER_CONTEXT overrides DOCKER_HOST'
  elif [[ -n ${DOCKER_HOST:-} ]]; then
    row 'Docker target' info ENV 'DOCKER_HOST is set'
  else
    row 'Docker target' info DEFAULT 'See docker context show'
  fi
  if server=$(docker info --format '{{.ServerVersion}}' 2>&1) && [[ -n $server ]]; then
    version=reachable
    if [[ $server =~ (^|[[:space:]])([0-9]+[.][0-9]+[.][0-9]+) ]]; then version=${BASH_REMATCH[2]}; fi
    row 'Docker engine' "$docker_need" OK "$version"
  else
    case "$server" in
      *'permission denied'*|*'Permission denied'*) reason='Access denied' ;;
      *'no such file or directory'*) reason='Socket or context missing' ;;
      *) reason='Unreachable' ;;
    esac
    issue 'Docker engine' "$docker_need" "$reason. Run docker info as the worker user"
  fi
  if compose=$(docker compose version --short 2>/dev/null) && [[ -n $compose ]]; then
    row Compose "$docker_need" OK "$compose"
  else
    issue Compose "$docker_need" 'Install the Docker Compose plugin'
  fi
else
  row 'Docker engine' "$docker_need" SKIP 'Needs Docker CLI'
  row Compose "$docker_need" SKIP 'Needs Docker CLI'
fi

echo
echo 'Project tools and providers (FOUND checks PATH only)'
tool python3 optional --version
tool go optional version
for name in javac mvn gradle pnpm yarn rustc cargo dotnet ruby bundle flutter gh glab claude codex; do
  tool "$name" optional
done
echo
echo "$failures required checks failed. See SETUP.md for fixes. Use make smoke after startup."
[[ $failures == 0 ]]

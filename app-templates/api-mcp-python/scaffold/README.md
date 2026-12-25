# App

An MCP server in Python, built on the official MCP SDK (FastMCP). Tools are plain, typed functions in
`src/app/tools/`; `src/app/server.py` registers them and serves them over stdio or streamable HTTP.

## Run locally

    ./start.sh            # installs on first start (uv), then serves streamable HTTP in the background
    ./stop.sh             # stops it

`./start.sh` prints `READY mcp http://127.0.0.1:18130/healthz` once the server answers; the MCP endpoint is
`http://127.0.0.1:18130/mcp` (stateless, so any MCP client can call it, Conductor's `LIST_MCP_TOOLS` and
`CALL_MCP_TOOL` among them). Its log is `.run/mcp.log`. `./start.sh --help` lists the variables it reads.

For a desktop client that starts the server itself, use stdio: `uv run app`.

## Test

    sh scripts/check.sh   # ruff check, ruff format --check, pytest (tools, tool list, the HTTP transport)

## Configure

Every setting is an environment variable (or a line in `.env`), listed in `.env.example`:

- `MCP_PORT` (default `18130`): the HTTP port. Pick another when it is taken: `MCP_PORT=18131 ./start.sh`.
- `MCP_HOST` (default `127.0.0.1`; the image uses `0.0.0.0`).
- `CONDUCTOR_SERVER_URL`: the Conductor server a tool's long work runs on; empty means none.

The server keeps no data, so there is no database to set up.

## Container

    docker build -t app .
    docker run -p 18130:18130 app      # http://127.0.0.1:18130/mcp

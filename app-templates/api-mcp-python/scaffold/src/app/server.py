"""The MCP server: every tool is registered here; the tools themselves live in app.tools.

Two transports: stdio (`app`, what a desktop MCP client starts) and streamable HTTP (`app --http`, what
./start.sh, the Docker image and Conductor's LIST_MCP_TOOLS / CALL_MCP_TOOL use) on MCP_HOST:MCP_PORT,
endpoint /mcp, with GET /healthz answering while the process runs.
"""

import logging
import os
import sys

from mcp.server.fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.tools import text

logging.basicConfig(stream=sys.stderr, level=logging.INFO)

# Stateless over HTTP: each request stands alone, so any MCP client works with it, Conductor's
# CALL_MCP_TOOL and LIST_MCP_TOOLS tasks among them (they send no session id; a stateful
# server answers them 400 "Missing session ID").
mcp = FastMCP(
    "app",
    stateless_http=True,
    host=os.environ.get("MCP_HOST", "127.0.0.1"),
    port=int(os.environ.get("MCP_PORT", "18130")),
)
mcp.tool()(text.word_count)


@mcp.custom_route("/healthz", methods=["GET"])
async def healthz(_: Request) -> JSONResponse:
    """Liveness: 200 while the process runs (start.sh and the container wait on it)."""
    return JSONResponse({"status": "ok"})


def main() -> None:
    """Serve over stdio, or over streamable HTTP with --http."""
    mcp.run(transport="streamable-http" if "--http" in sys.argv else "stdio")


if __name__ == "__main__":
    main()

"""Build the MCP application that exposes the CRM tools over stdio."""

from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from . import tools

SERVER_NAME = "binux-crm"


def build_app() -> FastMCP:
    app = FastMCP(SERVER_NAME)
    app.tool()(tools.search_customers)
    app.tool()(tools.propose_customer_import)
    app.tool()(tools.commit_customer_import)
    return app

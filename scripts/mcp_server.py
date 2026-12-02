#!/usr/bin/env python3
"""Official MCP stdio server for IncidentPilot (#322).

Exposes H3 allowlist tools via the Model Context Protocol
(``tools/list`` / ``tools/call``) using the ``mcp`` Python SDK. Permission
checks stay in ``IncidentPilotMcpFacade`` / ``AiToolBroker``.

Env:
  MCP_INCIDENT_ID   bound incident (required for scoped calls)
  MCP_ENVIRONMENT   default ``local``
  MCP_AUDIT_JSONL   optional path for audit JSONL
  DATABASE_URL      optional; enables evidence_projection_read
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from typing import Any
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
for part in (ROOT / "api", ROOT / "shared", ROOT / "adapters", ROOT / "remediation_worker"):
    s = str(part)
    if s not in sys.path:
        sys.path.insert(0, s)


def _build_facade():
    from incidentpilot_shared.ai_tool_broker import AiToolBroker
    from incidentpilot_shared.mcp_audit import McpAuditLog
    from incidentpilot_shared.mcp_facade import IncidentPilotMcpFacade
    from incidentpilot_shared.tool_scope import ToolScope

    incident_id = os.environ.get("MCP_INCIDENT_ID") or str(uuid4())
    environment = os.environ.get("MCP_ENVIRONMENT", "local")
    audit = McpAuditLog(caller_default="mcp-stdio")
    jsonl = os.environ.get("MCP_AUDIT_JSONL")
    if jsonl:
        audit.bind_jsonl(Path(jsonl))

    conn = None
    dsn = os.environ.get("DATABASE_URL")
    if dsn:
        try:
            import psycopg

            conn = psycopg.connect(dsn)
        except Exception as exc:  # noqa: BLE001
            print(f"mcp_server: DATABASE_URL unused ({exc})", file=sys.stderr)

    broker = AiToolBroker(
        scope=ToolScope(incident_id=incident_id, environment=environment),
        conn=conn,
    )
    return IncidentPilotMcpFacade(broker, audit=audit, caller="mcp-stdio")


def build_server(facade=None):
    """Construct low-level MCP ``Server`` wired to the façade."""
    from mcp import types
    from mcp.server.lowlevel import Server

    facade = facade or _build_facade()

    async def on_list_tools(_ctx: Any, _params: Any) -> types.ListToolsResult:
        tools = [
            types.Tool(
                name=t.name,
                description=t.description,
                input_schema=t.input_schema,
            )
            for t in facade.list_tools()
        ]
        return types.ListToolsResult(tools=tools)

    async def on_call_tool(_ctx: Any, params: Any) -> types.CallToolResult:
        name = str(params.name)
        arguments = dict(params.arguments or {})
        result = facade.call_tool(name, arguments, caller="mcp-stdio")
        content = [
            types.TextContent(type="text", text=block.get("text", ""))
            for block in result.content
            if isinstance(block, dict)
        ]
        if not content:
            content = [types.TextContent(type="text", text=result.error or "")]
        return types.CallToolResult(content=content, is_error=result.is_error)

    return Server(
        "incidentpilot",
        version="0.1.0",
        instructions=(
            "IncidentPilot AI sandbox tools. READ/PROPOSE/COLLECTOR_TRIGGER only. "
            "Never ACTION_EXECUTE, shell, GT, or severity/diagnose gates."
        ),
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
    ), facade


async def _run_stdio() -> None:
    from mcp.server.stdio import stdio_server

    server, _facade = build_server()
    init = server.create_initialization_options()
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, init)


def main() -> int:
    asyncio.run(_run_stdio())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

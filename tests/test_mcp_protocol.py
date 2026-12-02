"""Official MCP SDK protocol: client ↔ stdio server tools/list + tools/call (#322)."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from uuid import uuid4

import pytest

pytest.importorskip("mcp")

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "scripts" / "mcp_server.py"


@pytest.mark.asyncio
async def test_mcp_stdio_client_lists_and_calls_tools() -> None:
    """A real MCP client must connect, list_tools, and call_tool successfully."""
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    incident = str(uuid4())
    env = {
        **os.environ,
        "MCP_INCIDENT_ID": incident,
        "MCP_ENVIRONMENT": "local",
        "PYTHONPATH": os.pathsep.join(
            [
                str(ROOT / "shared"),
                str(ROOT / "api"),
                str(ROOT / "adapters"),
                os.environ.get("PYTHONPATH", ""),
            ]
        ),
    }
    params = StdioServerParameters(
        command=sys.executable,
        args=[str(SERVER)],
        env=env,
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            listed = await session.list_tools()
            names = {t.name for t in listed.tools}
            assert "telemetry_read" in names
            assert "action_propose" in names
            assert "ACTION_EXECUTE" not in names
            assert "shell" not in names

            ok = await session.call_tool(
                "telemetry_read",
                {"incident_id": incident, "query": "up"},
            )
            assert ok.is_error is False

            denied = await session.call_tool(
                "ACTION_EXECUTE",
                {"incident_id": incident, "action_id": "x"},
            )
            assert denied.is_error is True

"""MCP façade over ``AiToolBroker`` (#322).

Authority stays allowlist + ``ToolScope`` + domain gates. The official MCP
stdio server (``scripts/mcp_server.py``) wraps this façade — no second
permission model. Every ``call_tool`` is audit-logged (mi7).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from incidentpilot_shared.ai_tool_broker import AiToolBroker, ToolInvocationResult
from incidentpilot_shared.ai_tools import (
    DENIED_TOOL_NAMES,
    ToolDeniedError,
    ToolSchemaError,
)
from incidentpilot_shared.mcp_audit import McpAuditLog
from incidentpilot_shared.tool_scope import ScopeViolationError


@dataclass(frozen=True, slots=True)
class McpTool:
    """One tool descriptor in MCP list_tools form."""

    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass(frozen=True, slots=True)
class McpCallResult:
    """call_tool result — structured + text content for agent UIs."""

    ok: bool
    tool_name: str
    content: list[dict[str, Any]]
    is_error: bool = False
    data: dict[str, Any] | None = None
    error: str | None = None


class IncidentPilotMcpFacade:
    """Session-bound MCP surface: broker + fixed scope + audit log."""

    def __init__(
        self,
        broker: AiToolBroker,
        *,
        audit: McpAuditLog | None = None,
        caller: str = "mcp",
    ) -> None:
        self._broker = broker
        self._audit = audit or McpAuditLog(caller_default=caller)
        self._caller = caller

    @property
    def broker(self) -> AiToolBroker:
        return self._broker

    @property
    def audit(self) -> McpAuditLog:
        return self._audit

    def list_tools(self) -> list[McpTool]:
        """Only H3 allowlist names — deny matrix never appears here."""
        schemas = self._broker.schemas_for_llm()
        tools: list[McpTool] = []
        for spec in self._broker._registry.list_for_ai_sandbox():  # noqa: SLF001
            tools.append(
                McpTool(
                    name=spec.name,
                    description=spec.description,
                    input_schema=schemas[spec.name],
                )
            )
        names = {t.name for t in tools}
        if names & DENIED_TOOL_NAMES:
            raise RuntimeError(
                f"MCP list_tools leaked denied tools: {sorted(names & DENIED_TOOL_NAMES)}"
            )
        return tools

    def list_tool_names(self) -> frozenset[str]:
        return frozenset(t.name for t in self.list_tools())

    def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        caller: str | None = None,
        resource_owner_incident_id: str | None = None,
        resource_environment: str | None = None,
        resource_id: str | None = None,
    ) -> McpCallResult:
        """Dispatch via broker. Denied / unknown / scope failures → is_error."""
        args = dict(arguments or {})
        who = caller or self._caller
        try:
            result: ToolInvocationResult = self._broker.invoke(
                name,
                args,
                resource_owner_incident_id=resource_owner_incident_id,
                resource_environment=resource_environment,
                resource_id=resource_id,
            )
        except (ToolDeniedError, ToolSchemaError, ScopeViolationError) as exc:
            msg = f"{type(exc).__name__}: {exc}"
            call = McpCallResult(
                ok=False,
                tool_name=name,
                content=[{"type": "text", "text": msg}],
                is_error=True,
                error=msg,
            )
            self._audit.record(
                caller=who,
                tool_name=name,
                arguments=args,
                ok=False,
                is_error=True,
                error=msg,
                result_summary=None,
            )
            return call

        payload = dict(result.data or {})
        summary = str(payload)[:500]
        call = McpCallResult(
            ok=result.ok,
            tool_name=result.tool_name,
            content=[{"type": "text", "text": str(payload)}],
            is_error=not result.ok,
            data=payload,
        )
        self._audit.record(
            caller=who,
            tool_name=result.tool_name,
            arguments=args,
            ok=result.ok,
            is_error=not result.ok,
            error=None,
            result_summary=summary,
        )
        return call

    def as_mcp_tools_list_payload(self) -> dict[str, Any]:
        """JSON-RPC-ish tools/list result body."""
        return {
            "tools": [
                {
                    "name": t.name,
                    "description": t.description,
                    "inputSchema": t.input_schema,
                }
                for t in self.list_tools()
            ]
        }

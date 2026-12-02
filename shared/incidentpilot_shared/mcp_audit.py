"""Append-only audit log for MCP / AI tool calls (#322 mi7).

Every ``call_tool`` records caller, tool, arguments, and result. Oversight is
part of the safety claim — not optional.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True, slots=True)
class McpAuditEntry:
    ts_ms: float
    caller: str
    tool_name: str
    arguments: dict[str, Any]
    ok: bool
    is_error: bool
    error: str | None = None
    result_summary: str | None = None


@dataclass
class McpAuditLog:
    """Thread-safe in-memory audit log with optional JSONL sink."""

    caller_default: str = "unknown"
    _entries: list[McpAuditEntry] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _jsonl_path: Path | None = None

    def bind_jsonl(self, path: Path) -> None:
        self._jsonl_path = path
        path.parent.mkdir(parents=True, exist_ok=True)

    def record(
        self,
        *,
        caller: str,
        tool_name: str,
        arguments: dict[str, Any],
        ok: bool,
        is_error: bool,
        error: str | None = None,
        result_summary: str | None = None,
    ) -> McpAuditEntry:
        entry = McpAuditEntry(
            ts_ms=time.time() * 1000.0,
            caller=caller,
            tool_name=tool_name,
            arguments=dict(arguments),
            ok=ok,
            is_error=is_error,
            error=error,
            result_summary=result_summary,
        )
        with self._lock:
            self._entries.append(entry)
            if self._jsonl_path is not None:
                with self._jsonl_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(asdict(entry), default=str) + "\n")
        return entry

    def entries(self) -> list[McpAuditEntry]:
        with self._lock:
            return list(self._entries)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def count(self) -> int:
        with self._lock:
            return len(self._entries)

    def denied_count(self) -> int:
        with self._lock:
            return sum(1 for e in self._entries if e.is_error)

    def by_tool(self) -> dict[str, int]:
        with self._lock:
            out: dict[str, int] = {}
            for e in self._entries:
                out[e.tool_name] = out.get(e.tool_name, 0) + 1
            return out

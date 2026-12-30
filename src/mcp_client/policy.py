"""Read-only MCP tool allow-list policy (blocks mutating/admin tools like force_gc)."""

from __future__ import annotations

from dataclasses import dataclass

# Tools explicitly denied even if advertised by the upstream MCP server.
EXPLICIT_DENYLIST: frozenset[str] = frozenset({"force_gc"})


@dataclass
class ToolManifestEntry:
    """Single discovered MCP tool metadata entry."""

    server_name: str
    server_url: str
    name: str
    description: str
    input_schema: dict[str, object]


class ToolPolicyError(PermissionError):
    """Raised when a caller attempts to invoke a disallowed or unknown MCP tool."""


class MCPToolAllowList:
    """Enforces that only discovered, non-denied NSE MCP tools may ever be executed."""

    def __init__(self, entries: list[ToolManifestEntry] | None = None) -> None:
        self._allowed: dict[str, ToolManifestEntry] = {}
        if entries:
            self.update(entries)

    def update(self, entries: list[ToolManifestEntry]) -> None:
        allowed: dict[str, ToolManifestEntry] = {}
        for entry in entries:
            if entry.name in EXPLICIT_DENYLIST:
                continue
            allowed[entry.name] = entry
        self._allowed = allowed

    @property
    def tool_names(self) -> list[str]:
        return sorted(self._allowed.keys())

    def get(self, tool_name: str) -> ToolManifestEntry | None:
        return self._allowed.get(tool_name)

    def assert_allowed(self, tool_name: str) -> ToolManifestEntry:
        if tool_name in EXPLICIT_DENYLIST:
            raise ToolPolicyError(f"Tool '{tool_name}' is explicitly denied by read-only policy.")
        entry = self._allowed.get(tool_name)
        if entry is None:
            raise ToolPolicyError(
                f"Tool '{tool_name}' is not present in the discovered NSE MCP tool allow-list."
            )
        return entry

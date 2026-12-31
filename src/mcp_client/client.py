"""Real NSE MCP client using official mcp SDK (Streamable HTTP + SSE fallback)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import random
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx2
from mcp import ClientSession
from mcp.client import sse, streamable_http
from redis.asyncio import Redis

from src.config import Settings
from src.guardrails.classifiers import sanitise_tool_payload_text
from src.mcp_client.policy import EXPLICIT_DENYLIST, MCPToolAllowList, ToolManifestEntry
from src.observability.logging import get_logger
from src.observability.metrics import MCP_CALL_COUNT, MCP_CALL_LATENCY_S
from src.schemas import MCPServerHealth
from src.storage.repository import AuditRepository

logger = get_logger(__name__)

_USER_AGENT = "nse-mcp-assistant/0.1.0"


class MCPClientError(RuntimeError):
    """Raised when an NSE MCP server call fails after retries."""

    def __init__(
        self, message: str, *, server: str = "", tool: str = "", status: int | None = None
    ):
        super().__init__(message)
        self.server = server
        self.tool = tool
        self.status = status


def _sha256_json(payload: Any) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return f"sha256:{hashlib.sha256(canonical.encode('utf-8')).hexdigest()}"


def _extract_result_payload(result: Any) -> dict[str, Any]:
    """Convert MCP CallToolResult into a JSON-serialisable dict."""
    structured = getattr(result, "structured_content", None) or getattr(
        result, "structuredContent", None
    )
    if isinstance(structured, dict) and structured:
        return structured

    content = getattr(result, "content", None) or []
    texts: list[str] = []
    for block in content:
        txt = getattr(block, "text", None)
        if isinstance(txt, str):
            texts.append(txt)
    if len(texts) == 1:
        raw_text = texts[0].strip()
        try:
            parsed = json.loads(raw_text)
            if isinstance(parsed, dict):
                return parsed
            return {"data": parsed}
        except json.JSONDecodeError:
            return {"text": sanitise_tool_payload_text(raw_text)}
    if texts:
        return {"text_blocks": [sanitise_tool_payload_text(t) for t in texts]}
    return {"raw": str(result)}


def _extract_as_of(payload: dict[str, Any]) -> str | None:
    for key in ("date", "as_of", "asOf", "end_date", "endDate", "trade_date", "timestamp"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()[:64]
    data = payload.get("data")
    if isinstance(data, dict):
        return _extract_as_of(data)
    return None


def _unwrap_exception_message(exc: BaseException) -> str:
    if isinstance(exc, BaseExceptionGroup):
        parts = [_unwrap_exception_message(sub) for sub in exc.exceptions]
        return "; ".join(parts)
    return f"{type(exc).__name__}: {exc}"


class NSEMCPManager:
    """Manages handshake, manifest caching, allow-list enforcement, and provenance logging."""

    def __init__(
        self,
        settings: Settings,
        audit_repo: AuditRepository,
        redis: Redis | None = None,
    ) -> None:
        self._settings = settings
        self._audit = audit_repo
        self._redis = redis
        self.allow_list = MCPToolAllowList()
        self.manifest_version: str = ""
        self.server_health: dict[str, MCPServerHealth] = {}
        self.servers: dict[str, str] = {
            "bhavcopy": settings.nse_mcp_bhavcopy_url,
            "cmmkt": settings.nse_mcp_cmmkt_url,
        }
        self._manifest_entries: list[ToolManifestEntry] = []
        self._replay_fixtures: dict[str, Any] = {}
        if settings.nse_mcp_replay_mode:
            self._load_replay_fixtures(settings.nse_mcp_replay_dir)

    def _load_replay_fixtures(self, fixture_dir: Path) -> None:
        if not fixture_dir.exists():
            logger.warning("mcp_replay_dir_missing", path=str(fixture_dir))
            return
        for json_file in fixture_dir.glob("*.json"):
            try:
                data = json.loads(json_file.read_text(encoding="utf-8"))
                self._replay_fixtures[json_file.stem] = data
            except Exception as exc:
                logger.warning("mcp_replay_load_error", file=str(json_file), error=str(exc))

    async def _discover_server(
        self, server_name: str, url: str
    ) -> tuple[list[ToolManifestEntry], str, str]:
        """Connect via Streamable HTTP (fallback SSE), initialise, and list tools."""
        transports = (
            ("streamable_http", "sse")
            if self._settings.nse_mcp_transport == "auto"
            else (self._settings.nse_mcp_transport,)
        )
        last_err = ""
        for transport in transports:
            try:
                if transport == "streamable_http":
                    http_client = httpx2.AsyncClient(
                        timeout=httpx2.Timeout(self._settings.nse_mcp_timeout_s, read=45.0),
                        headers={"User-Agent": _USER_AGENT},
                    )
                    async with (
                        http_client,
                        streamable_http.streamable_http_client(
                            url, http_client=http_client
                        ) as streams,
                    ):
                        read, write = streams[0], streams[1]
                        async with ClientSession(read, write) as session:
                            init = await session.initialize()
                            tools_res = await session.list_tools()
                else:
                    async with (
                        sse.sse_client(
                            url,
                            headers={"User-Agent": _USER_AGENT},
                            timeout=self._settings.nse_mcp_timeout_s,
                        ) as (read, write),
                        ClientSession(read, write) as session,
                    ):
                        init = await session.initialize()
                        tools_res = await session.list_tools()

                entries: list[ToolManifestEntry] = []
                for t in tools_res.tools:
                    schema = (
                        getattr(t, "input_schema", None) or getattr(t, "inputSchema", None) or {}
                    )
                    entries.append(
                        ToolManifestEntry(
                            server_name=server_name,
                            server_url=url,
                            name=t.name,
                            description=t.description or "",
                            input_schema=dict(schema) if isinstance(schema, dict) else {},
                        )
                    )
                info = getattr(init, "server_info", None) or getattr(init, "serverInfo", None)
                remote_name = getattr(info, "name", server_name)
                return entries, transport, str(remote_name)
            except BaseException as exc:
                last_err = _unwrap_exception_message(exc)
                logger.warning(
                    "mcp_discover_transport_failed",
                    server=server_name,
                    transport=transport,
                    error=last_err,
                )
        raise MCPClientError(f"Discovery failed for {server_name}: {last_err}", server=server_name)

    async def initialize_manifests(self) -> list[ToolManifestEntry]:
        """Perform handshake with both NSE MCP servers, cache manifest in Redis with TTL."""
        if self._settings.nse_mcp_replay_mode:
            entries = self._entries_from_snapshot_or_fixtures()
            self._manifest_entries = entries
            self.allow_list.update(entries)
            self.manifest_version = _sha256_json([e.name for e in entries])[:23]
            for name, url in self.servers.items():
                count = sum(1 for e in entries if e.server_name == name)
                self.server_health[name] = MCPServerHealth(
                    name=name,
                    url=url,
                    transport="replay",
                    status="replay",
                    tool_count=count,
                    manifest_version=self.manifest_version,
                )
            logger.info(
                "mcp_manifest_replay_loaded",
                version=self.manifest_version,
                tool_count=len(entries),
            )
            return entries

        # Attempt Redis cache hit first to speed up rolling restarts.
        cached = await self._read_manifest_cache()
        if cached:
            self._manifest_entries = cached
            self.allow_list.update(cached)
            self.manifest_version = _sha256_json([e.name for e in cached])[:23]
            for name, url in self.servers.items():
                count = sum(1 for e in cached if e.server_name == name)
                self.server_health[name] = MCPServerHealth(
                    name=name,
                    url=url,
                    transport="cached",
                    status="ok" if count > 0 else "degraded",
                    tool_count=count,
                    manifest_version=self.manifest_version,
                )
            return cached

        all_entries: list[ToolManifestEntry] = []
        for server_name, url in self.servers.items():
            try:
                entries, transport, remote_name = await self._discover_server(server_name, url)
                all_entries.extend(entries)
                version_hash = _sha256_json([e.name for e in entries])[:23]
                self.server_health[server_name] = MCPServerHealth(
                    name=remote_name,
                    url=url,
                    transport=transport,
                    status="ok",
                    tool_count=len(entries),
                    manifest_version=version_hash,
                )
                logger.info(
                    "mcp_server_discovered",
                    server=remote_name,
                    transport=transport,
                    tools=len(entries),
                    denied=sorted(EXPLICIT_DENYLIST.intersection(e.name for e in entries)),
                    manifest_version=version_hash,
                )
            except MCPClientError as exc:
                self.server_health[server_name] = MCPServerHealth(
                    name=server_name,
                    url=url,
                    transport=self._settings.nse_mcp_transport,
                    status="unreachable",
                    tool_count=0,
                    last_error=str(exc),
                )
                logger.error("mcp_server_unreachable", server=server_name, error=str(exc))

        if all_entries:
            self._manifest_entries = all_entries
            self.allow_list.update(all_entries)
            self.manifest_version = _sha256_json([e.name for e in all_entries])[:23]
            await self._write_manifest_cache(all_entries)
        else:
            # Load bundled manifest snapshot for schema awareness without marking servers healthy.
            fallback_entries = self._entries_from_snapshot_or_fixtures()
            if fallback_entries:
                self._manifest_entries = fallback_entries
                self.allow_list.update(fallback_entries)
                self.manifest_version = _sha256_json([e.name for e in fallback_entries])[:23]

        return self._manifest_entries

    def _entries_from_snapshot_or_fixtures(self) -> list[ToolManifestEntry]:
        candidates = (
            Path("tests/fixtures/nse_mcp/manifest_snapshot.json"),
            Path("data/mcp_manifest_snapshot.json"),
        )
        for path in candidates:
            if not path.exists():
                continue
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                entries: list[ToolManifestEntry] = []
                for server_name, payload in raw.items():
                    if not isinstance(payload, dict) or "tools" not in payload:
                        continue
                    url = str(payload.get("url", self.servers.get(server_name, "")))
                    for tool in payload["tools"]:
                        entries.append(
                            ToolManifestEntry(
                                server_name=server_name,
                                server_url=url,
                                name=str(tool["name"]),
                                description=str(tool.get("description") or ""),
                                input_schema=dict(tool.get("inputSchema") or {}),
                            )
                        )
                if entries:
                    return entries
            except Exception as exc:
                logger.warning("manifest_snapshot_read_failed", path=str(path), error=str(exc))
        return []

    async def _read_manifest_cache(self) -> list[ToolManifestEntry] | None:
        if self._redis is None:
            return None
        try:
            raw = await self._redis.get("mcp:manifest:v1")
            if not raw:
                return None
            items = json.loads(raw)
            return [ToolManifestEntry(**item) for item in items]
        except Exception:
            return None

    async def _write_manifest_cache(self, entries: list[ToolManifestEntry]) -> None:
        if self._redis is None:
            return
        try:
            payload = [
                {
                    "server_name": e.server_name,
                    "server_url": e.server_url,
                    "name": e.name,
                    "description": e.description,
                    "input_schema": e.input_schema,
                }
                for e in entries
            ]
            await self._redis.set(
                "mcp:manifest:v1",
                json.dumps(payload),
                ex=self._settings.nse_mcp_manifest_ttl_s,
            )
        except Exception as exc:
            logger.warning("mcp_manifest_cache_write_failed", error=str(exc))

    def manifest_dicts(self) -> list[dict[str, Any]]:
        return [
            {
                "server": e.server_url,
                "server_name": e.server_name,
                "name": e.name,
                "description": e.description,
                "input_schema": e.input_schema,
            }
            for e in self._manifest_entries
            if e.name not in EXPLICIT_DENYLIST
        ]

    async def _invoke_replay(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Lookup fixture payload in offline replay fallback mode (clearly labelled)."""
        raw_blob = self._replay_fixtures.get("responses", {})
        fixture_map = raw_blob.get("responses", raw_blob) if isinstance(raw_blob, dict) else {}
        # Deterministic key lookup: tool::sorted-args, then tool::symbol, then tool name.
        arg_sig = json.dumps(arguments, sort_keys=True, separators=(",", ":"))
        exact_key = f"{tool_name}::{arg_sig}"
        if exact_key in fixture_map:
            return dict(fixture_map[exact_key])
        symbol = arguments.get("symbol")
        if symbol and f"{tool_name}::{str(symbol).upper()}" in fixture_map:
            return dict(fixture_map[f"{tool_name}::{str(symbol).upper()}"])
        if tool_name in fixture_map:
            return dict(fixture_map[tool_name])
        return {"error": f"No replay fixture for {tool_name}({arguments})"}

    async def call_tool(
        self,
        request_id: str,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        """Validate against allow-list, call NSE MCP (with retry+jitter), and persist provenance."""
        entry = self.allow_list.assert_allowed(tool_name)
        raw_request = {"tool": tool_name, "arguments": arguments}
        start_total = time.perf_counter()

        if self._settings.nse_mcp_replay_mode:
            payload = await self._invoke_replay(tool_name, arguments)
            duration_ms = round((time.perf_counter() - start_total) * 1000.0, 2)
            raw_hash = _sha256_json(payload)
            as_of = _extract_as_of(payload)
            await self._audit.save_provenance(
                request_id=request_id,
                server_url=f"replay://{entry.server_url}",
                tool_name=tool_name,
                arguments=arguments,
                raw_request=raw_request,
                raw_response=payload,
                http_status=200 if "error" not in payload else 404,
                duration_ms=duration_ms,
                raw_hash=raw_hash,
                as_of=as_of,
            )
            return {
                "server": f"replay://{entry.server_url}",
                "tool": tool_name,
                "arguments": arguments,
                "payload": payload,
                "raw_hash": raw_hash,
                "as_of": as_of,
                "fetched_at": datetime.now(UTC).isoformat(),
                "duration_ms": duration_ms,
                "data_mode": "replay_fixture",
            }

        last_err = ""
        for attempt in range(self._settings.nse_mcp_max_retries):
            t0 = time.perf_counter()
            try:
                http_client = httpx2.AsyncClient(
                    timeout=httpx2.Timeout(self._settings.nse_mcp_timeout_s, read=45.0),
                    headers={"User-Agent": _USER_AGENT},
                )
                async with (
                    http_client,
                    streamable_http.streamable_http_client(
                        entry.server_url, http_client=http_client
                    ) as streams,
                ):
                    read, write = streams[0], streams[1]
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        result = await session.call_tool(tool_name, arguments)

                duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                payload = _extract_result_payload(result)
                is_error = bool(
                    getattr(result, "is_error", False) or getattr(result, "isError", False)
                )
                raw_hash = _sha256_json(payload)
                as_of = _extract_as_of(payload)
                status_label = "tool_error" if is_error else "ok"
                MCP_CALL_COUNT.labels(entry.server_name, tool_name, status_label).inc()
                MCP_CALL_LATENCY_S.labels(entry.server_name, tool_name).observe(
                    duration_ms / 1000.0
                )

                await self._audit.save_provenance(
                    request_id=request_id,
                    server_url=entry.server_url,
                    tool_name=tool_name,
                    arguments=arguments,
                    raw_request=raw_request,
                    raw_response=payload,
                    http_status=500 if is_error else 200,
                    duration_ms=duration_ms,
                    raw_hash=raw_hash,
                    as_of=as_of,
                )
                return {
                    "server": entry.server_url,
                    "tool": tool_name,
                    "arguments": arguments,
                    "payload": payload,
                    "raw_hash": raw_hash,
                    "as_of": as_of,
                    "fetched_at": datetime.now(UTC).isoformat(),
                    "duration_ms": duration_ms,
                    "is_error": is_error,
                    "data_mode": "live_mcp",
                }
            except BaseException as exc:
                duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                last_err = _unwrap_exception_message(exc)
                MCP_CALL_COUNT.labels(entry.server_name, tool_name, "error").inc()
                # Check for rate limit hints to apply longer jittered backoff.
                is_429 = "429" in last_err
                if attempt < self._settings.nse_mcp_max_retries - 1:
                    base = 1.5 if is_429 else 0.5
                    delay = min(6.0, base * (2**attempt)) + random.uniform(0.1, 0.5)  # noqa: S311
                    logger.warning(
                        "mcp_call_retry",
                        tool=tool_name,
                        attempt=attempt + 1,
                        delay_s=round(delay, 2),
                        error=last_err,
                    )
                    await asyncio.sleep(delay)
                    continue

                await self._audit.save_provenance(
                    request_id=request_id,
                    server_url=entry.server_url,
                    tool_name=tool_name,
                    arguments=arguments,
                    raw_request=raw_request,
                    raw_response={"error": last_err},
                    http_status=429 if is_429 else 503,
                    duration_ms=duration_ms,
                    raw_hash=_sha256_json({"error": last_err}),
                    as_of=None,
                )
                raise MCPClientError(
                    f"NSE MCP call failed for {tool_name}: {last_err}",
                    server=entry.server_url,
                    tool=tool_name,
                    status=429 if is_429 else 503,
                ) from exc

        raise MCPClientError(
            f"NSE MCP call exhausted retries for {tool_name}: {last_err}",
            server=entry.server_url,
            tool=tool_name,
        )

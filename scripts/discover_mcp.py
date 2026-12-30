"""Debug NSE MCP handshake with unwrapped ExceptionGroup and raw JSON-RPC POST probe."""

from __future__ import annotations

import asyncio
import json
import traceback
from pathlib import Path
from typing import Any

import httpx
import httpx2
from mcp import ClientSession
from mcp.client import streamable_http


def _unwrap_exc(exc: BaseException) -> list[str]:
    if isinstance(exc, BaseExceptionGroup):
        out: list[str] = []
        for sub in exc.exceptions:
            out.extend(_unwrap_exc(sub))
        return out
    return [f"{type(exc).__name__}: {exc}"]


async def raw_probe(name: str, url: str) -> None:
    print(f"\n=== RAW HTTP PROBE {name}: {url} ===")
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "nse-mcp-assistant-probe", "version": "0.1.0"},
        },
    }
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "User-Agent": "nse-mcp-assistant/0.1.0",
    }
    async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
        try:
            r = await client.post(url, json=payload, headers=headers)
            print(
                f"HTTP {r.status_code} | CT={r.headers.get('content-type')} | SID={r.headers.get('mcp-session-id')}"
            )
            print("Body[:600]:", r.text[:600])
        except Exception as exc:
            print(f"RAW ERR: {type(exc).__name__}: {exc}")


async def sdk_probe(name: str, url: str) -> dict[str, Any]:
    print(f"\n=== SDK PROBE {name}: {url} ===")
    http_client = httpx2.AsyncClient(
        timeout=httpx2.Timeout(30.0, read=60.0),
        headers={"User-Agent": "nse-mcp-assistant/0.1.0"},
    )
    async with http_client:
        async with streamable_http.streamable_http_client(url, http_client=http_client) as streams:
            read, write = streams[0], streams[1]
            async with ClientSession(read, write) as session:
                init = await session.initialize()
                tools_res = await session.list_tools()
                tools_data = []
                for t in tools_res.tools:
                    schema = (
                        getattr(t, "input_schema", None) or getattr(t, "inputSchema", None) or {}
                    )
                    tools_data.append(
                        {
                            "name": t.name,
                            "description": t.description,
                            "inputSchema": schema,
                        }
                    )
                info = getattr(init, "server_info", None) or getattr(init, "serverInfo", None)
                proto = getattr(init, "protocol_version", None) or getattr(
                    init, "protocolVersion", ""
                )
                print(
                    f"Server: {info.name} v{info.version} | Protocol: {proto} | Tools: {len(tools_data)}"
                )
                for td in tools_data:
                    first = (
                        (td["description"] or "").splitlines()[0][:120] if td["description"] else ""
                    )
                    print(f"  - {td['name']}: {first}")
                return {
                    "server_name": info.name,
                    "server_version": info.version,
                    "protocol_version": str(proto),
                    "url": url,
                    "tools": tools_data,
                }


async def probe_private() -> None:
    print("\n=== PRIVATE ENDPOINTS ===")
    endpoints = [
        ("http://10.210.9.107:8000/v1", "Qwen/Qwen3.8-27B-FP8"),
        ("http://10.210.8.28:8080/v1", "google/gemma-4-26B-A4B-it-qat-q4_0-gguf"),
        ("http://10.210.9.107:8000/v1", "unsloth/Inkling-2-Mini-GGUF:UD-Q8_K_XL"),
        (
            "http://10.210.8.27:8080/v1",
            "HauhauCS/Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive:IQ3_M",
        ),
        ("http://10.210.8.29:8080/v1", "HauhauCS/GPT-OSS-20B-Uncensored-HauhauCS-Aggressive:MXFP4"),
    ]
    async with httpx.AsyncClient(timeout=15.0) as client:
        for base, model in endpoints:
            try:
                rm = await client.get(f"{base}/models", timeout=5.0)
                print(f"  {base} /models => HTTP {rm.status_code} | {rm.text[:180]}")
            except Exception as exc:
                print(f"  {base} /models => ERR {type(exc).__name__}: {exc}")
                continue
            try:
                rc = await client.post(
                    f"{base}/chat/completions",
                    json={
                        "model": model,
                        "messages": [{"role": "user", "content": "Reply with OK only."}],
                        "max_tokens": 12,
                        "temperature": 0.0,
                    },
                    timeout=15.0,
                )
                print(f"    chat({model}) => HTTP {rc.status_code} | {rc.text[:220]}")
            except Exception as exc:
                print(f"    chat({model}) => ERR {type(exc).__name__}: {exc}")


async def main() -> None:
    out: dict[str, Any] = {}
    for name, url in [
        ("bhavcopy", "https://mcp.nseindia.in/bhavcopy/cm/mcp"),
        ("cmmkt", "https://mcp.nseindia.in/cmmkt/mcp"),
    ]:
        await raw_probe(name, url)
        try:
            out[name] = await sdk_probe(name, url)
        except BaseException as exc:
            print(f"SDK UNWRAPPED ERR on {name}:", _unwrap_exc(exc))
            traceback.print_exception(type(exc), exc, exc.__traceback__, limit=3)
            out[name] = {"error": _unwrap_exc(exc)}

    out_path = Path("data/mcp_manifest_snapshot.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    await probe_private()


if __name__ == "__main__":
    asyncio.run(main())

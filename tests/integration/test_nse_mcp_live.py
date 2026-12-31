"""Live NSE MCP integration & manifest drift contract tests (run nightly)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from src.config import Settings
from src.mcp_client.client import NSEMCPManager
from src.storage.repository import InMemoryAuditRepository


@pytest.mark.integration
@pytest.mark.asyncio
async def test_live_nse_mcp_handshake_and_manifest_contract() -> None:
    cfg = Settings(nse_mcp_replay_mode=False, nse_mcp_timeout_s=25.0)
    repo = InMemoryAuditRepository()
    mgr = NSEMCPManager(cfg, repo, redis=None)
    entries = await mgr.initialize_manifests()
    assert len(entries) >= 30
    assert "get_ltp_by_date" in mgr.allow_list.tool_names
    assert "cm_get_stock_quote" in mgr.allow_list.tool_names
    assert "force_gc" not in mgr.allow_list.tool_names

    snapshot_path = Path("tests/fixtures/nse_mcp/manifest_snapshot.json")
    if await asyncio.to_thread(snapshot_path.exists):
        raw_text = await asyncio.to_thread(snapshot_path.read_text, "utf-8")
        snap = json.loads(raw_text)
        expected_tools = {
            t["name"]
            for srv in snap.values()
            if isinstance(srv, dict)
            for t in srv.get("tools", [])
        }
        actual_tools = {e.name for e in entries}
        missing = expected_tools - actual_tools
        assert not missing, f"Upstream MCP manifest drift — missing tools: {sorted(missing)}"

    await repo.save_question("int-1", "RELIANCE close 2024-12-31")
    res = await mgr.call_tool(
        "int-1", "get_ltp_by_date", {"symbol": "RELIANCE", "date": "2024-12-31"}
    )
    assert res["raw_hash"].startswith("sha256:")
    assert res["data_mode"] == "live_mcp"

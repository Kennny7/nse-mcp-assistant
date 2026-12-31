"""Fetch real NSE MCP payloads for replay fixtures and compute independent ground truth."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from src.config import get_settings
from src.mcp_client.client import NSEMCPManager
from src.storage.repository import InMemoryAuditRepository


def _sig(tool: str, args: dict[str, Any]) -> str:
    return f"{tool}::{json.dumps(args, sort_keys=True, separators=(',', ':'))}"


async def main() -> None:
    settings = get_settings().model_copy(
        update={"nse_mcp_replay_mode": False, "nse_mcp_timeout_s": 25.0}
    )
    repo = InMemoryAuditRepository()
    mgr = NSEMCPManager(settings, repo, redis=None)
    await mgr.initialize_manifests()

    # Curated real queries covering easy + hard evaluation questions & replay demo.
    calls: list[tuple[str, dict[str, Any]]] = [
        # Single-symbol lookups (2024-12-31 and 2025-12-31)
        ("get_ltp_by_date", {"symbol": "RELIANCE", "date": "2024-12-31"}),
        ("get_ltp_by_date", {"symbol": "TCS", "date": "2024-12-31"}),
        ("get_ltp_by_date", {"symbol": "INFY", "date": "2024-12-31"}),
        ("get_ltp_by_date", {"symbol": "HDFCBANK", "date": "2024-12-31"}),
        ("get_ltp_by_date", {"symbol": "ITC", "date": "2024-12-31"}),
        # 5-bank comparison endpoints (CY2024 and CY2025)
        ("get_ltp_by_date", {"symbol": "HDFCBANK", "date": "2024-01-01"}),
        ("get_ltp_by_date", {"symbol": "ICICIBANK", "date": "2024-01-01"}),
        ("get_ltp_by_date", {"symbol": "SBIN", "date": "2024-01-01"}),
        ("get_ltp_by_date", {"symbol": "KOTAKBANK", "date": "2024-01-01"}),
        ("get_ltp_by_date", {"symbol": "AXISBANK", "date": "2024-01-01"}),
        ("get_ltp_by_date", {"symbol": "ICICIBANK", "date": "2024-12-31"}),
        ("get_ltp_by_date", {"symbol": "SBIN", "date": "2024-12-31"}),
        ("get_ltp_by_date", {"symbol": "KOTAKBANK", "date": "2024-12-31"}),
        ("get_ltp_by_date", {"symbol": "AXISBANK", "date": "2024-12-31"}),
        # CY2025 5-bank comparison endpoints (for "last year" relative to 2026-12-30)
        ("get_ltp_by_date", {"symbol": "HDFCBANK", "date": "2025-12-30"}),
        ("get_ltp_by_date", {"symbol": "ICICIBANK", "date": "2025-12-30"}),
        ("get_ltp_by_date", {"symbol": "SBIN", "date": "2025-12-30"}),
        ("get_ltp_by_date", {"symbol": "KOTAKBANK", "date": "2025-12-30"}),
        ("get_ltp_by_date", {"symbol": "AXISBANK", "date": "2025-12-30"}),
        ("get_ltp_by_date", {"symbol": "HDFCBANK", "date": "2026-12-30"}),
        ("get_ltp_by_date", {"symbol": "ICICIBANK", "date": "2026-12-30"}),
        ("get_ltp_by_date", {"symbol": "SBIN", "date": "2026-12-30"}),
        ("get_ltp_by_date", {"symbol": "KOTAKBANK", "date": "2026-12-30"}),
        ("get_ltp_by_date", {"symbol": "AXISBANK", "date": "2026-12-30"}),
        # IT FY25 comparisons
        ("get_ltp_by_date", {"symbol": "TCS", "date": "2024-04-01"}),
        ("get_ltp_by_date", {"symbol": "INFY", "date": "2024-04-01"}),
        ("get_ltp_by_date", {"symbol": "WIPRO", "date": "2024-04-01"}),
        ("get_ltp_by_date", {"symbol": "TCS", "date": "2025-03-31"}),
        ("get_ltp_by_date", {"symbol": "INFY", "date": "2025-03-31"}),
        ("get_ltp_by_date", {"symbol": "WIPRO", "date": "2025-03-31"}),
        # Corporate actions
        (
            "get_corporate_actions",
            {"symbol": "HDFCBANK", "fromDate": "2024-01-01", "toDate": "2024-12-31"},
        ),
        (
            "get_corporate_actions",
            {"symbol": "ICICIBANK", "fromDate": "2024-01-01", "toDate": "2024-12-31"},
        ),
        (
            "get_corporate_actions",
            {"symbol": "SBIN", "fromDate": "2024-01-01", "toDate": "2024-12-31"},
        ),
        (
            "get_corporate_actions",
            {"symbol": "KOTAKBANK", "fromDate": "2024-01-01", "toDate": "2024-12-31"},
        ),
        (
            "get_corporate_actions",
            {"symbol": "AXISBANK", "fromDate": "2024-01-01", "toDate": "2024-12-31"},
        ),
        (
            "get_corporate_actions",
            {"symbol": "INFY", "fromDate": "2021-12-31", "toDate": "2026-12-30"},
        ),
        (
            "get_corporate_actions",
            {"symbol": "WIPRO", "fromDate": "2024-04-01", "toDate": "2025-03-31"},
        ),
        (
            "get_corporate_actions",
            {"symbol": "TCS", "fromDate": "2024-04-01", "toDate": "2025-03-31"},
        ),
        (
            "get_corporate_actions",
            {"symbol": "INFY", "fromDate": "2024-04-01", "toDate": "2025-03-31"},
        ),
        (
            "get_corporate_actions",
            {"symbol": "RELIANCE", "fromDate": "2021-12-31", "toDate": "2026-12-30"},
        ),
        # Analytics & live tools
        ("get_52_week_high_low", {"symbol": "TCS"}),
        ("get_52_week_high_low", {"symbol": "RELIANCE"}),
        ("moving_average", {"symbol": "HINDALCO", "days": 50}),
        ("moving_average", {"symbol": "RELIANCE", "days": 200}),
        ("get_volatility", {"symbol": "TATASTEEL", "days": 30}),
        ("get_volume_analysis", {"symbol": "ICICIBANK", "days": 30}),
        ("get_price_performance", {"symbol": "INFY"}),
        ("get_bulk_quote", {"symbols": ["RELIANCE", "TCS", "INFY"]}),
        ("get_top_movers", {"date": "2024-12-31", "n": 5, "direction": "gain"}),
        ("get_top_movers", {"date": "2024-12-31", "n": 5, "direction": "loss"}),
        ("get_top_by_volume", {"date": "2024-12-31", "n": 5, "sortBy": "volume"}),
        ("get_market_breadth", {"date": "2024-12-31"}),
        ("get_market_mood", {"date": "2024-12-31"}),
        (
            "get_stock_vs_index",
            {"symbol": "RELIANCE", "indexName": "Nifty 50", "months": 12, "date": "2024-12-31"},
        ),
        ("get_index_performance", {"indexName": "Nifty 50", "date": "2024-12-31"}),
        ("get_index_valuation", {"indexName": "Nifty 50", "months": 24, "date": "2024-12-31"}),
        (
            "compare_indices",
            {
                "indexNames": ["Nifty 50", "Nifty Bank", "Nifty IT"],
                "months": 6,
                "date": "2024-12-31",
            },
        ),
        ("get_index_movers", {"date": "2024-12-31", "period": "1M", "n": 5, "scope": "equity"}),
        ("compare_stocks", {"symbols": ["TCS", "INFY", "WIPRO"], "months": 6}),
        # Live market tools
        ("cm_get_stock_quote", {"symbol": "RELIANCE"}),
        ("cm_get_stock_quote", {"symbol": "TCS"}),
        ("cm_get_index_quote", {"indexName": "NIFTY 50"}),
        ("nse_get_market_movers", {"indexName": "", "limit": 5}),
        ("nse_get_market_movers", {"indexName": "NIFTY", "limit": 5}),
        ("cm_get_data_status", {}),
        ("get_cache_status", {}),
    ]

    responses: dict[str, Any] = {}
    ok = 0
    for tool, args in calls:
        key = _sig(tool, args)
        try:
            res = await mgr.call_tool("fixture-build", tool, args)
            responses[key] = res["payload"]
            ok += 1
            print(f"[OK]  {tool} {args}")
        except Exception as exc:
            print(f"[ERR] {tool} {args} -> {exc}")

    out_path = Path("tests/fixtures/nse_mcp/responses.json")
    await asyncio.to_thread(out_path.parent.mkdir, parents=True, exist_ok=True)
    payload_str = json.dumps({"captured_from": "live_nse_mcp", "responses": responses}, indent=2)
    await asyncio.to_thread(out_path.write_text, payload_str, "utf-8")
    print(f"\nCaptured {ok}/{len(calls)} live NSE MCP responses into {out_path}")

    # Independently print bank CY2024 and FY25 IT rankings for verification.
    def close_of(sym: str, dt: str) -> float | None:
        p = responses.get(_sig("get_ltp_by_date", {"symbol": sym, "date": dt}), {})
        for k in ("close", "ltp", "closePrice", "lastPrice"):
            v = p.get(k)
            if isinstance(v, (int, float)):
                return float(v)
        return None

    print("\n--- CY2024 5-bank returns (ground truth) ---")
    for sym in ("HDFCBANK", "ICICIBANK", "SBIN", "KOTAKBANK", "AXISBANK"):
        s, e = close_of(sym, "2024-01-01"), close_of(sym, "2024-12-31")
        if s and e:
            print(f"  {sym}: {s} -> {e} ({(e - s) / s * 100:+.2f}%)")

    print("\n--- FY25 IT returns (ground truth) ---")
    for sym in ("TCS", "INFY", "WIPRO"):
        s, e = close_of(sym, "2024-04-01"), close_of(sym, "2025-03-31")
        if s and e:
            print(f"  {sym}: {s} -> {e} ({(e - s) / s * 100:+.2f}%)")


if __name__ == "__main__":
    asyncio.run(main())

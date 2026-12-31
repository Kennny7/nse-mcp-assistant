"""Deterministic planner mapping plain-English NSE questions to allow-listed MCP tool calls."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta

from src.agent.dates import DateWindow, get_reference_date, resolve_date_window
from src.agent.symbols import resolve_symbols


@dataclass
class PlannedToolCall:
    """Single allow-listed NSE MCP tool invocation planned for a question."""

    tool_name: str
    arguments: dict[str, object]
    role: str = "primary"  # "primary" | "corporate_action" | "comparison_endpoint"
    symbol: str | None = None


@dataclass
class QueryPlan:
    """Structured execution plan produced before any MCP call is dispatched."""

    intent: str
    calls: list[PlannedToolCall] = field(default_factory=list)
    symbols: list[str] = field(default_factory=list)
    date_window: DateWindow | None = None
    clarification_code: str | None = None
    clarification_detail: str | None = None
    needs_llm_planner: bool = False
    index_names: list[str] = field(default_factory=list)


_INDEX_ALIASES: tuple[tuple[str, str], ...] = (
    ("nifty midcap 100", "Nifty Midcap 100"),
    ("nifty smallcap 100", "NIFTY Smallcap 100"),
    ("nifty next 50", "Nifty Next 50"),
    ("nifty bank", "Nifty Bank"),
    ("bank nifty", "Nifty Bank"),
    ("banknifty", "Nifty Bank"),
    ("nifty it", "Nifty IT"),
    ("nifty pharma", "Nifty Pharma"),
    ("nifty auto", "Nifty Auto"),
    ("nifty fmcg", "Nifty FMCG"),
    ("nifty metal", "Nifty Metal"),
    ("nifty 500", "Nifty 500"),
    ("nifty 100", "Nifty 100"),
    ("nifty 50", "Nifty 50"),
    ("nifty50", "Nifty 50"),
    ("india vix", "India VIX"),
)

_LIVE_INDEX_NAMES: dict[str, str] = {
    "Nifty 50": "NIFTY 50",
    "Nifty Bank": "NIFTY BANK",
    "Nifty IT": "NIFTY IT",
    "Nifty Next 50": "NIFTY NEXT 50",
    "Nifty Midcap 100": "NIFTY MIDCAP 100",
    "NIFTY Smallcap 100": "NIFTY SMLCAP 100",
    "Nifty Pharma": "NIFTY PHARMA",
    "Nifty Auto": "NIFTY AUTO",
    "Nifty FMCG": "NIFTY FMCG",
    "Nifty Metal": "NIFTY METAL",
    "Nifty 500": "NIFTY 500",
    "Nifty 100": "NIFTY 100",
    "India VIX": "INDIA VIX",
}

_CONTRADICTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bhighest\s+price\b.*\blowest\s+close\b", re.I),
    re.compile(r"\bhighest\s+close\b.*\blowest\s+close\b.*\bsame\s+day\b", re.I),
    re.compile(r"\bbest\s+and\s+worst\s+(?:single\s+)?stock\b", re.I),
    re.compile(r"\bgained\s+more\s+than\s+\d+%?\s+and\s+(?:also\s+)?fell\b", re.I),
    re.compile(r"\bnegative\s+gain\s+that\s+is\s+positive\b", re.I),
    re.compile(r"\bboth\s+lowest\s+and\s+highest\b", re.I),
)


def _extract_indices(text: str) -> list[str]:
    lowered = text.lower()
    found: list[str] = []
    for alias, canonical in _INDEX_ALIASES:
        if alias in lowered and canonical not in found:
            found.append(canonical)
    return found


def _extract_int(text: str, pattern: str, default: int, lo: int, hi: int) -> int:
    match = re.search(pattern, text, re.I)
    if not match:
        return default
    val = int(match.group(1))
    return max(lo, min(hi, val))


def _months_between(start_d: date, end_d: date) -> int:
    days = max(1, (end_d - start_d).days)
    return max(1, min(24, round(days / 30.4)))


def _detect_contradiction(text: str) -> bool:
    return any(p.search(text) for p in _CONTRADICTION_PATTERNS)


def build_query_plan(question: str, reference_date_str: str | None = None) -> QueryPlan:
    """Convert a sanitised plain-English question into a validated MCP QueryPlan."""
    ref_date = get_reference_date(reference_date_str)
    lowered = question.lower()

    if _detect_contradiction(question):
        return QueryPlan(
            intent="clarification",
            clarification_code="CONTRADICTORY_QUERY",
            clarification_detail=(
                "Specify one metric (for example, highest intraday high or lowest close)."
            ),
        )

    sym_res = resolve_symbols(question)
    indices = _extract_indices(question)
    win = resolve_date_window(question, reference_date=ref_date)

    if sym_res.ambiguous and not sym_res.symbols:
        term, candidates = next(iter(sym_res.ambiguous.items()))
        return QueryPlan(
            intent="clarification",
            clarification_code="AMBIGUOUS_SYMBOL",
            clarification_detail=f"'{term}' matches multiple NSE tickers: {', '.join(candidates)}.",
        )

    # 1. Explicit cache/data status inquiries.
    if "data freshness" in lowered or "cache status" in lowered or "data status" in lowered:
        return QueryPlan(
            intent="status",
            calls=[
                PlannedToolCall("cm_get_data_status", {}, role="primary"),
                PlannedToolCall("get_cache_status", {}, role="primary"),
            ],
            date_window=win,
        )

    # 2. Index comparison / valuation / movers / quote.
    if len(indices) >= 2 and any(
        k in lowered for k in ("compare", "vs", "versus", "outperform", "better")
    ):
        months = (
            _months_between(win.start_date, win.end_date)
            if win.start_date and win.end_date and win.mode == "range"
            else 6
        )
        end_str = win.end_date.isoformat() if win.end_date else ref_date.isoformat()
        return QueryPlan(
            intent="compare_indices",
            index_names=indices,
            date_window=win,
            calls=[
                PlannedToolCall(
                    "compare_indices",
                    {"indexNames": indices[:10], "months": months, "date": end_str},
                    role="primary",
                )
            ],
        )

    if (
        sym_res.symbols
        and indices
        and any(
            k in lowered
            for k in ("vs", "versus", "against", "benchmark", "beta", "correlat", "outperform")
        )
    ):
        months = (
            _months_between(win.start_date, win.end_date)
            if win.start_date and win.end_date and win.mode == "range"
            else 12
        )
        end_str = win.end_date.isoformat() if win.end_date else ref_date.isoformat()
        sym = sym_res.symbols[0]
        return QueryPlan(
            intent="stock_vs_index",
            symbols=[sym],
            index_names=[indices[0]],
            date_window=win,
            calls=[
                PlannedToolCall(
                    "get_stock_vs_index",
                    {"symbol": sym, "indexName": indices[0], "months": months, "date": end_str},
                    role="primary",
                    symbol=sym,
                )
            ],
        )

    if indices and not sym_res.symbols:
        idx_name = indices[0]
        if any(
            k in lowered
            for k in ("p/e", "pe ratio", "p/b", "pb ratio", "valuation", "dividend yield")
        ):
            months = _extract_int(lowered, r"(\d+)\s*months?", 24, 1, 60)
            end_str = win.end_date.isoformat() if win.end_date else ref_date.isoformat()
            return QueryPlan(
                intent="index_valuation",
                index_names=[idx_name],
                date_window=win,
                calls=[
                    PlannedToolCall(
                        "get_index_valuation",
                        {"indexName": idx_name, "months": months, "date": end_str},
                        role="primary",
                    )
                ],
            )
        if win.mode == "live" or any(k in lowered for k in ("live", "today", "current")):
            live_name = _LIVE_INDEX_NAMES.get(idx_name, idx_name.upper())
            return QueryPlan(
                intent="index_live",
                index_names=[idx_name],
                date_window=win,
                calls=[
                    PlannedToolCall("cm_get_index_quote", {"indexName": live_name}, role="primary")
                ],
            )
        end_str = win.end_date.isoformat() if win.end_date else ref_date.isoformat()
        return QueryPlan(
            intent="index_performance",
            index_names=[idx_name],
            date_window=win,
            calls=[
                PlannedToolCall(
                    "get_index_performance",
                    {"indexName": idx_name, "date": end_str},
                    role="primary",
                )
            ],
        )

    # 3. Market breadth / mood / sector index movers.
    if any(
        k in lowered
        for k in ("market breadth", "advances and declines", "advance decline", "a/d ratio")
    ):
        target = win.end_date.isoformat() if win.end_date else ref_date.isoformat()
        return QueryPlan(
            intent="market_breadth",
            date_window=win,
            calls=[PlannedToolCall("get_market_breadth", {"date": target}, role="primary")],
        )

    if any(k in lowered for k in ("market mood", "india vix mood", "sentiment read")):
        target = win.end_date.isoformat() if win.end_date else ref_date.isoformat()
        return QueryPlan(
            intent="market_mood",
            date_window=win,
            calls=[PlannedToolCall("get_market_mood", {"date": target}, role="primary")],
        )

    if any(k in lowered for k in ("sector", "sectoral")) and any(
        k in lowered for k in ("gainer", "loser", "mover", "top", "best", "worst")
    ):
        target = win.end_date.isoformat() if win.end_date else ref_date.isoformat()
        period = (
            "1Y"
            if "year" in lowered
            else "1M"
            if "month" in lowered
            else "1W"
            if "week" in lowered
            else "1D"
        )
        n = _extract_int(lowered, r"top\s+(\d+)", 5, 1, 20)
        return QueryPlan(
            intent="index_movers",
            date_window=win,
            calls=[
                PlannedToolCall(
                    "get_index_movers",
                    {"date": target, "period": period, "n": n, "scope": "equity"},
                    role="primary",
                )
            ],
        )

    # 4. Top gainers / losers / most traded by volume.
    if any(
        k in lowered
        for k in (
            "most traded",
            "highest volume",
            "top by volume",
            "actively traded",
            "highest turnover",
        )
    ):
        n = _extract_int(lowered, r"top\s+(\d+)", 5, 1, 50)
        sort_by = "value" if "turnover" in lowered or "value" in lowered else "volume"
        target = win.end_date.isoformat() if win.end_date else ref_date.isoformat()
        return QueryPlan(
            intent="top_by_volume",
            date_window=win,
            calls=[
                PlannedToolCall(
                    "get_top_by_volume",
                    {"date": target, "n": n, "sortBy": sort_by},
                    role="primary",
                )
            ],
        )

    if any(
        k in lowered
        for k in (
            "top gainer",
            "top loser",
            "gainers",
            "losers",
            "market movers",
            "biggest gain",
            "biggest drop",
        )
    ):
        n = _extract_int(lowered, r"top\s+(\d+)", 5, 1, 50)
        if win.mode == "single" and win.end_date and win.end_date < ref_date:
            direction = "loss" if ("loser" in lowered or "drop" in lowered) else "gain"
            return QueryPlan(
                intent="top_movers_historical",
                date_window=win,
                calls=[
                    PlannedToolCall(
                        "get_top_movers",
                        {"date": win.end_date.isoformat(), "n": n, "direction": direction},
                        role="primary",
                    )
                ],
            )
        idx_filter = ""
        if "banknifty" in lowered or "bank nifty" in lowered or "nifty bank" in lowered:
            idx_filter = "BANKNIFTY"
        elif "next 50" in lowered:
            idx_filter = "NIFTYNEXT50"
        elif "nifty 50" in lowered or "nifty50" in lowered:
            idx_filter = "NIFTY"
        return QueryPlan(
            intent="market_movers_live",
            date_window=win,
            calls=[
                PlannedToolCall(
                    "nse_get_market_movers",
                    {"indexName": idx_filter, "limit": n},
                    role="primary",
                )
            ],
        )

    # 5. Multi-symbol comparisons ("Which of these five banks grew most last year? ...").
    if len(sym_res.symbols) >= 2:
        syms = sym_res.symbols[:10]
        if (
            any(k in lowered for k in ("latest", "current", "live", "today", "quote"))
            and win.mode != "range"
        ):
            return QueryPlan(
                intent="bulk_quote",
                symbols=syms,
                date_window=win,
                calls=[PlannedToolCall("get_bulk_quote", {"symbols": syms}, role="primary")],
            )
        if win.mode == "single" and win.start_date:
            calls = [
                PlannedToolCall(
                    "get_ltp_by_date",
                    {"symbol": s, "date": win.start_date.isoformat()},
                    role="primary",
                    symbol=s,
                )
                for s in syms
            ]
            return QueryPlan(
                intent="multi_symbol_date_lookup",
                symbols=syms,
                date_window=win,
                calls=calls,
            )
        if win.mode == "range" and win.start_date and win.end_date:
            calls = []
            # Use exact start/end LTP queries for explicit date/CY/FY windows so math is exact.
            for s in syms:
                calls.append(
                    PlannedToolCall(
                        "get_ltp_by_date",
                        {"symbol": s, "date": win.start_date.isoformat()},
                        role="comparison_endpoint",
                        symbol=s,
                    )
                )
                calls.append(
                    PlannedToolCall(
                        "get_ltp_by_date",
                        {"symbol": s, "date": win.end_date.isoformat()},
                        role="comparison_endpoint",
                        symbol=s,
                    )
                )
                calls.append(
                    PlannedToolCall(
                        "get_corporate_actions",
                        {
                            "symbol": s,
                            "fromDate": win.start_date.isoformat(),
                            "toDate": win.end_date.isoformat(),
                        },
                        role="corporate_action",
                        symbol=s,
                    )
                )
            return QueryPlan(
                intent="compare_stocks_range",
                symbols=syms,
                date_window=win,
                calls=calls,
            )
        # Default trailing 12-month comparison if "grew" / "compare" with unspecified window?
        if any(
            k in lowered for k in ("compare", "grew", "perform", "return", "most", "outperform")
        ):
            months = 12 if "year" in lowered else 6
            calls = [
                PlannedToolCall(
                    "compare_stocks", {"symbols": syms, "months": months}, role="primary"
                )
            ]
            ca_start = (ref_date - timedelta(days=int(months * 31))).isoformat()
            for s in syms:
                calls.append(
                    PlannedToolCall(
                        "get_corporate_actions",
                        {"symbol": s, "fromDate": ca_start, "toDate": ref_date.isoformat()},
                        role="corporate_action",
                        symbol=s,
                    )
                )
            return QueryPlan(
                intent="compare_stocks",
                symbols=syms,
                date_window=win,
                calls=calls,
            )
        return QueryPlan(
            intent="bulk_quote",
            symbols=syms,
            date_window=win,
            calls=[PlannedToolCall("get_bulk_quote", {"symbols": syms}, role="primary")],
        )

    # 6. Single-symbol lookups & analytics.
    if len(sym_res.symbols) == 1:
        sym = sym_res.symbols[0]
        if any(k in lowered for k in ("corporate action", "split", "bonus", "dividend", "ex-date")):
            from_d = (
                win.start_date.isoformat()
                if win.start_date
                else (ref_date - timedelta(days=365 * 5)).isoformat()
            )
            to_d = win.end_date.isoformat() if win.end_date else ref_date.isoformat()
            return QueryPlan(
                intent="corporate_actions",
                symbols=[sym],
                date_window=win,
                calls=[
                    PlannedToolCall(
                        "get_corporate_actions",
                        {"symbol": sym, "fromDate": from_d, "toDate": to_d},
                        role="primary",
                        symbol=sym,
                    )
                ],
            )
        if any(k in lowered for k in ("52-week", "52 week", "52w", "yearly high", "yearly low")):
            ca_from = (ref_date - timedelta(days=365)).isoformat()
            return QueryPlan(
                intent="week_52_high_low",
                symbols=[sym],
                date_window=win,
                calls=[
                    PlannedToolCall(
                        "get_52_week_high_low", {"symbol": sym}, role="primary", symbol=sym
                    ),
                    PlannedToolCall(
                        "get_corporate_actions",
                        {"symbol": sym, "fromDate": ca_from, "toDate": ref_date.isoformat()},
                        role="corporate_action",
                        symbol=sym,
                    ),
                ],
            )
        if any(k in lowered for k in ("moving average", "sma")):
            days = _extract_int(lowered, r"(\d+)[-\s]*day", 50, 5, 252)
            return QueryPlan(
                intent="moving_average",
                symbols=[sym],
                date_window=win,
                calls=[
                    PlannedToolCall(
                        "moving_average", {"symbol": sym, "days": days}, role="primary", symbol=sym
                    )
                ],
            )
        if "volatil" in lowered:
            days = _extract_int(lowered, r"(\d+)[-\s]*day", 30, 10, 252)
            return QueryPlan(
                intent="volatility",
                symbols=[sym],
                date_window=win,
                calls=[
                    PlannedToolCall(
                        "get_volatility", {"symbol": sym, "days": days}, role="primary", symbol=sym
                    )
                ],
            )
        if "volume" in lowered:
            days = _extract_int(lowered, r"(\d+)[-\s]*day", 30, 5, 252)
            return QueryPlan(
                intent="volume_analysis",
                symbols=[sym],
                date_window=win,
                calls=[
                    PlannedToolCall(
                        "get_volume_analysis",
                        {"symbol": sym, "days": days},
                        role="primary",
                        symbol=sym,
                    )
                ],
            )
        if win.mode == "live":
            return QueryPlan(
                intent="live_quote",
                symbols=[sym],
                date_window=win,
                calls=[
                    PlannedToolCall(
                        "cm_get_stock_quote", {"symbol": sym}, role="primary", symbol=sym
                    )
                ],
            )
        if win.mode == "single" and win.start_date:
            return QueryPlan(
                intent="ltp_by_date",
                symbols=[sym],
                date_window=win,
                calls=[
                    PlannedToolCall(
                        "get_ltp_by_date",
                        {"symbol": sym, "date": win.start_date.isoformat()},
                        role="primary",
                        symbol=sym,
                    )
                ],
            )
        if win.mode == "range" and win.start_date and win.end_date:
            return QueryPlan(
                intent="single_symbol_range",
                symbols=[sym],
                date_window=win,
                calls=[
                    PlannedToolCall(
                        "get_ltp_by_date",
                        {"symbol": sym, "date": win.start_date.isoformat()},
                        role="comparison_endpoint",
                        symbol=sym,
                    ),
                    PlannedToolCall(
                        "get_ltp_by_date",
                        {"symbol": sym, "date": win.end_date.isoformat()},
                        role="comparison_endpoint",
                        symbol=sym,
                    ),
                    PlannedToolCall(
                        "get_corporate_actions",
                        {
                            "symbol": sym,
                            "fromDate": win.start_date.isoformat(),
                            "toDate": win.end_date.isoformat(),
                        },
                        role="corporate_action",
                        symbol=sym,
                    ),
                ],
            )
        if any(
            k in lowered
            for k in ("perform", "return", "1w", "1m", "3m", "6m", "1y", "how did", "how has")
        ):
            ca_from = (ref_date - timedelta(days=365)).isoformat()
            return QueryPlan(
                intent="price_performance",
                symbols=[sym],
                date_window=win,
                calls=[
                    PlannedToolCall(
                        "get_price_performance", {"symbol": sym}, role="primary", symbol=sym
                    ),
                    PlannedToolCall(
                        "get_corporate_actions",
                        {"symbol": sym, "fromDate": ca_from, "toDate": ref_date.isoformat()},
                        role="corporate_action",
                        symbol=sym,
                    ),
                ],
            )
        # Missing date check on historical close/price phrasing without "latest"/"current"/"live".
        if any(
            k in lowered for k in ("close", "closing price", "ltp", "price on", "was ")
        ) and not any(k in lowered for k in ("latest", "current", "live", "now")):
            return QueryPlan(
                intent="clarification",
                symbols=[sym],
                clarification_code="MISSING_DATE",
                clarification_detail=(
                    f"Specify a trading date (YYYY-MM-DD) or ask for {sym}'s live/latest quote."
                ),
            )
        return QueryPlan(
            intent="bulk_quote",
            symbols=[sym],
            date_window=win,
            calls=[
                PlannedToolCall("get_bulk_quote", {"symbols": [sym]}, role="primary", symbol=sym)
            ],
        )

    # 7. Ambiguous general market/performance question lacking symbol or date.
    if any(
        k in lowered
        for k in ("closing price", "close price", "price", "growth", "return", "stock", "share")
    ):
        return QueryPlan(
            intent="clarification",
            clarification_code="CLARIFICATION_REQUIRED",
            clarification_detail=(
                "Include the exact NSE symbol(s) (e.g., RELIANCE, HDFCBANK, TCS) "
                "and date or period."
            ),
            needs_llm_planner=True,
        )

    return QueryPlan(
        intent="clarification",
        clarification_code="CLARIFICATION_REQUIRED",
        needs_llm_planner=True,
    )

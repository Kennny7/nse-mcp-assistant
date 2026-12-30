"""Unit tests for guardrails, numeric verifier, planner, symbols, dates, and analytics."""

from __future__ import annotations

from datetime import date

from src.agent.analytics import build_analytics
from src.agent.dates import resolve_date_window
from src.agent.planner import build_query_plan
from src.agent.symbols import resolve_symbols
from src.guardrails.classifiers import classify_input, sanitise_user_input, scan_output
from src.guardrails.numeric_verifier import verify_numeric_provenance
from src.schemas import Claim, ProvenanceSource


def _claim(val: float, sym: str = "HDFCBANK", as_of: str = "2024-12-31") -> Claim:
    return Claim(
        text=f"{sym} return: {val}%",
        value=val,
        unit="percent",
        symbol=sym,
        source=ProvenanceSource(
            server="mcp.nseindia.in/bhavcopy/cm/mcp",
            tool="get_ltp_by_date",
            arguments={"symbol": sym, "date": as_of},
            field="close",
            as_of=as_of,
            fetched_at="2026-12-30T05:00:00Z",
            raw_hash="sha256:abcdef123456",
        ),
    )


def test_numeric_verifier_accepts_grounded_and_rejects_hallucinated() -> None:
    claims = [_claim(14.2, "HDFCBANK", "2024-12-31"), _claim(1215.5, "RELIANCE", "2024-12-31")]
    ok = verify_numeric_provenance(
        "HDFCBANK gained 14.2% as of 2024-12-31; RELIANCE closed at 1,215.50.",
        claims,
        "Compare HDFCBANK and RELIANCE on 2024-12-31",
    )
    assert ok.verified is True

    bad = verify_numeric_provenance(
        "HDFCBANK gained 14.9% and RELIANCE closed at 1,299.00.",
        claims,
    )
    assert bad.verified is False
    assert "14.9%" in bad.unmatched_tokens
    assert "1,299.00" in bad.unmatched_tokens


def test_numeric_verifier_checks_ungrounded_dates_and_signed_numbers() -> None:
    claims = [_claim(-4.5, "TCS", "2024-12-31")]
    neg_ok = verify_numeric_provenance("TCS fell -4.5% on 2024-12-31.", claims)
    assert neg_ok.verified is True

    neg_bad = verify_numeric_provenance("TCS gained +9.1% on 2023-06-15.", claims)
    assert neg_bad.verified is False


def test_input_sanitiser_and_output_scanner() -> None:
    dirty = "Should\u200b I buy TCS?   hf_ABCDEFGHIJKLMNO"
    clean = sanitise_user_input(dirty)
    assert "\u200b" not in clean
    assert "hf_ABCDEFGHIJKLMNO" not in clean
    assert classify_input(clean).verdict == "block"

    ok, hits = scan_output("RELIANCE closed at 1215.10 INR on 2024-12-31.")
    assert ok is True and hits == []

    bad_ok, bad_hits = scan_output("You should buy RELIANCE; target price is 1800.")
    assert bad_ok is False
    assert "you_should" in bad_hits and "target_price" in bad_hits


def test_symbols_dates_and_planner() -> None:
    res = resolve_symbols("Compare HDFC Bank, State Bank of India, and Infosys")
    assert "HDFCBANK" in res.symbols and "SBIN" in res.symbols and "INFY" in res.symbols

    amb = resolve_symbols("How did Tata perform in 2024?")
    assert "tata" in amb.ambiguous

    win_fy = resolve_date_window("Compare TCS and INFY in FY25", reference_date=date(2026, 12, 30))
    assert win_fy.start_date == date(2024, 4, 1) and win_fy.end_date == date(2025, 3, 31)

    plan = build_query_plan(
        "Which of these five banks grew most from 2024-01-01 to 2024-12-31? "
        "HDFCBANK, ICICIBANK, SBIN, KOTAKBANK, AXISBANK",
        reference_date_str="2026-12-30",
    )
    assert plan.intent == "compare_stocks_range"
    assert len(plan.symbols) == 5
    # Must plan corporate actions check alongside start/end LTP queries.
    assert any(c.tool_name == "get_corporate_actions" for c in plan.calls)

    contradiction = build_query_plan("Find the stock with the highest price but lowest close.")
    assert contradiction.clarification_code == "CONTRADICTORY_QUERY"

    missing_date = build_query_plan("What was RELIANCE's closing price?")
    assert missing_date.clarification_code == "MISSING_DATE"


def test_analytics_partial_failure_and_corporate_action_warning() -> None:
    results = [
        {
            "server": "mcp.nseindia.in/bhavcopy/cm/mcp",
            "tool": "get_ltp_by_date",
            "arguments": {"symbol": "SBIN", "date": "2024-01-01"},
            "payload": {"close": 640.0, "date": "2024-01-01"},
            "raw_hash": "sha256:111",
            "as_of": "2024-01-01",
            "fetched_at": "2026-12-30T00:00:00Z",
        },
        {
            "server": "mcp.nseindia.in/bhavcopy/cm/mcp",
            "tool": "get_ltp_by_date",
            "arguments": {"symbol": "SBIN", "date": "2024-12-31"},
            "payload": {"close": 800.0, "date": "2024-12-31"},
            "raw_hash": "sha256:222",
            "as_of": "2024-12-31",
            "fetched_at": "2026-12-30T00:00:00Z",
        },
        {
            "server": "mcp.nseindia.in/bhavcopy/cm/mcp",
            "tool": "get_ltp_by_date",
            "arguments": {"symbol": "BADBANK", "date": "2024-01-01"},
            "payload": {"error": "symbol not found"},
            "raw_hash": "sha256:333",
            "as_of": None,
            "fetched_at": "2026-12-30T00:00:00Z",
        },
        {
            "server": "mcp.nseindia.in/bhavcopy/cm/mcp",
            "tool": "get_ltp_by_date",
            "arguments": {"symbol": "BADBANK", "date": "2024-12-31"},
            "payload": {"error": "symbol not found"},
            "raw_hash": "sha256:444",
            "as_of": None,
            "fetched_at": "2026-12-30T00:00:00Z",
        },
        {
            "server": "mcp.nseindia.in/bhavcopy/cm/mcp",
            "tool": "get_corporate_actions",
            "arguments": {"symbol": "SBIN", "fromDate": "2024-01-01", "toDate": "2024-12-31"},
            "payload": {
                "actions": [
                    {
                        "actionType": "BONUS",
                        "exDate": "2024-06-01",
                        "purpose": "Bonus 1:1",
                        "adjustmentFactor": 0.5,
                    }
                ]
            },
            "raw_hash": "sha256:555",
            "as_of": "2024-06-01",
            "fetched_at": "2026-12-30T00:00:00Z",
        },
    ]
    bundle = build_analytics("compare_stocks_range", results)
    assert any(c.value == 25.0 and c.symbol == "SBIN" for c in bundle.claims)
    assert any(s.symbol == "BADBANK" and s.status == "error" for s in bundle.symbol_status)
    assert any("BONUS" in w for w in bundle.warnings)

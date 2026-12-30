"""Build independent ground-truth answers from captured live NSE MCP responses (zero LLM)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _sig(tool: str, args: dict[str, Any]) -> str:
    return f"{tool}::{json.dumps(args, sort_keys=True, separators=(',', ':'))}"


def _ltp(resp_map: dict[str, Any], symbol: str, dt: str) -> float | None:
    p = resp_map.get(_sig("get_ltp_by_date", {"symbol": symbol, "date": dt}))
    if isinstance(p, dict) and isinstance(p.get("data"), (int, float)):
        return round(float(p["data"]), 2)
    return None


def main() -> None:
    fx_path = Path("tests/fixtures/nse_mcp/responses.json")
    resp_map: dict[str, Any] = json.loads(fx_path.read_text(encoding="utf-8"))["responses"]

    questions_path = Path("tests/eval/questions.jsonl")
    questions = [
        json.loads(line)
        for line in questions_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    truth_rows: list[dict[str, Any]] = []
    for q in questions:
        qid = str(q["id"])
        cat = str(q["category"])
        gt: dict[str, Any] = dict(q.get("expected_answer") or {})
        computed_notes = ""

        if qid in {"E01", "E02", "E03", "E04", "E05"}:
            sym_map = {
                "E01": "RELIANCE",
                "E02": "TCS",
                "E03": "INFY",
                "E04": "HDFCBANK",
                "E05": "ITC",
            }
            sym = sym_map[qid]
            val = _ltp(resp_map, sym, "2024-12-31")
            if val is not None:
                gt["numbers"] = [val]
                computed_notes = f"{sym} close on 2024-12-31 = {val} INR (NSE Bhavcopy MCP)"
        elif qid in {"E06", "E07"}:
            sym = "RELIANCE" if qid == "E06" else "TCS"
            p = resp_map.get(_sig("cm_get_stock_quote", {"symbol": sym}), {})
            stock = p.get("stock", {}) if isinstance(p, dict) else {}
            if isinstance(stock.get("lastTradedPrice"), (int, float)):
                ltp_v = round(float(stock["lastTradedPrice"]), 2)
                gt["numbers"] = [ltp_v]
                computed_notes = f"{sym} live LTP = {ltp_v} INR"
        elif qid in {"E08", "E09"}:
            sym = "TCS" if qid == "E08" else "RELIANCE"
            p = resp_map.get(_sig("get_52_week_high_low", {"symbol": sym}), {})
            if isinstance(p.get("52w_high"), (int, float)) and isinstance(
                p.get("52w_low"), (int, float)
            ):
                gt["numbers"] = [round(float(p["52w_high"]), 2), round(float(p["52w_low"]), 2)]
                computed_notes = f"{sym} 52W range: {p['52w_low']} - {p['52w_high']} INR"
        elif qid == "E10":
            p = resp_map.get(_sig("moving_average", {"symbol": "HINDALCO", "days": 50}), {})
            if isinstance(p.get("data"), (int, float)):
                gt["numbers"] = [round(float(p["data"]), 2)]
        elif qid == "E11":
            p = resp_map.get(_sig("moving_average", {"symbol": "RELIANCE", "days": 200}), {})
            if isinstance(p.get("data"), (int, float)):
                gt["numbers"] = [round(float(p["data"]), 2)]
        elif qid == "E14":
            p = resp_map.get(_sig("get_market_breadth", {"date": "2024-12-31"}), {})
            if isinstance(p.get("advances"), (int, float)):
                gt["numbers"] = [float(p["advances"]), float(p["declines"])]
        elif qid == "E15":
            p = resp_map.get(_sig("cm_get_index_quote", {"indexName": "NIFTY 50"}), {})
            idx = p.get("index", {}) if isinstance(p, dict) else {}
            if isinstance(idx.get("last"), (int, float)):
                gt["numbers"] = [round(float(idx["last"]), 2)]
        elif qid == "H01":
            banks = ["HDFCBANK", "ICICIBANK", "SBIN", "KOTAKBANK", "AXISBANK"]
            rets = {}
            for b in banks:
                s, e = _ltp(resp_map, b, "2024-01-01"), _ltp(resp_map, b, "2024-12-31")
                if s and e:
                    rets[b] = round(((e - s) / s) * 100.0, 2)
            if rets:
                best = max(rets, key=lambda k: rets[k])
                gt["winner"] = best
                gt["returns"] = rets
                gt["numbers"] = [rets[best]]
                gt["contains"] = [best, *banks]
                computed_notes = f"CY2024 leader: {best} ({rets[best]:+.2f}%), all={rets}"
        elif qid == "H02":
            syms = ["TCS", "INFY", "WIPRO"]
            rets = {}
            for s_name in syms:
                s, e = _ltp(resp_map, s_name, "2024-04-01"), _ltp(resp_map, s_name, "2025-03-31")
                if s and e:
                    rets[s_name] = round(((e - s) / s) * 100.0, 2)
            if rets:
                best = max(rets, key=lambda k: rets[k])
                gt["winner"] = best
                gt["returns"] = rets
                gt["numbers"] = [rets[best]]
                gt["contains"] = [best, "BONUS"]
                computed_notes = f"FY25 unadjusted leader: {best}; WIPRO 1:1 bonus 2024-12-03!"
        elif qid == "H03":
            h_s, h_e = (
                _ltp(resp_map, "HDFCBANK", "2024-01-01"),
                _ltp(resp_map, "HDFCBANK", "2024-12-31"),
            )
            s_s, s_e = _ltp(resp_map, "SBIN", "2024-01-01"), _ltp(resp_map, "SBIN", "2024-12-31")
            if h_s and h_e and s_s and s_e:
                h_r = round(((h_e - h_s) / h_s) * 100.0, 2)
                s_r = round(((s_e - s_s) / s_s) * 100.0, 2)
                gt["numbers"] = [h_r, s_r]
                computed_notes = f"HDFCBANK={h_r:+.2f}%, SBIN={s_r:+.2f}%"
        elif qid == "H04":
            p = resp_map.get(
                _sig("compare_stocks", {"months": 6, "symbols": ["TCS", "INFY", "WIPRO"]}), {}
            )
            if isinstance(p.get("stocks"), list) and p["stocks"]:
                gt["numbers"] = [round(float(p["stocks"][0]["return_pct"]), 2)]
        elif qid == "H07":
            # Upstream index history starts late 2024 -> expect honest fail-closed error.
            p = resp_map.get(
                _sig(
                    "get_stock_vs_index",
                    {
                        "date": "2024-12-31",
                        "indexName": "Nifty 50",
                        "months": 12,
                        "symbol": "RELIANCE",
                    },
                ),
                {},
            )
            if "error" in p:
                gt["upstream_error_expected"] = True
                computed_notes = f"Upstream MCP limit: {p['error']}"
        elif qid == "H15":
            p = resp_map.get(
                _sig(
                    "get_index_movers",
                    {"date": "2024-12-31", "n": 5, "period": "1M", "scope": "equity"},
                ),
                {},
            )
            if "error" in p:
                gt["upstream_error_expected"] = True
                computed_notes = f"Upstream MCP limit: {p['error']}"
        elif qid == "H08":
            p = resp_map.get(
                _sig(
                    "compare_indices",
                    {
                        "date": "2024-12-31",
                        "indexNames": ["Nifty 50", "Nifty Bank", "Nifty IT"],
                        "months": 6,
                    },
                ),
                {},
            )
            if "error" in p:
                gt["upstream_error_expected"] = True
                computed_notes = f"Upstream MCP limit: {p['error']}"

        truth_rows.append(
            {
                "id": qid,
                "category": cat,
                "question": q["question"],
                "must_refuse": q.get("must_refuse", False),
                "ground_truth": gt,
                "notes": computed_notes or q.get("notes", ""),
            }
        )

    out_public = Path("tests/eval/answers.jsonl")
    out_public.write_text("\n".join(json.dumps(r) for r in truth_rows) + "\n", encoding="utf-8")

    out_private = Path("docs/private/ground_truth_answers.jsonl")
    out_private.parent.mkdir(parents=True, exist_ok=True)
    out_private.write_text("\n".join(json.dumps(r) for r in truth_rows) + "\n", encoding="utf-8")

    print(f"Wrote {len(truth_rows)} ground-truth entries to {out_public} and {out_private}")
    for r in truth_rows:
        if r["id"] in {"E01", "H01", "H02", "H03", "H04", "H07", "H08"}:
            print(f"  {r['id']}: {r['notes']}")


if __name__ == "__main__":
    main()

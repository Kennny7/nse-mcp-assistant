"""Deterministic analytics converting raw NSE MCP tool results into verified Claim objects."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from src.schemas import Claim, ProvenanceSource, SymbolStatus


@dataclass
class AnalyticsBundle:
    """Computed deterministic claims, prose draft, per-symbol statuses, and warnings."""

    claims: list[Claim] = field(default_factory=list)
    deterministic_answer: str = ""
    symbol_status: list[SymbolStatus] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    confidence: str = "high"


def _source(
    call_res: dict[str, Any], field_name: str, as_of_override: str | None = None
) -> ProvenanceSource:
    return ProvenanceSource(
        server=str(call_res.get("server", "")),
        tool=str(call_res.get("tool", "")),
        arguments=dict(call_res.get("arguments", {})),
        field=field_name,
        as_of=as_of_override or call_res.get("as_of"),
        fetched_at=str(call_res.get("fetched_at", "")),
        raw_hash=str(call_res.get("raw_hash", "")),
    )


def _to_float(val: Any) -> float | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str):
        cleaned = val.replace(",", "").replace("%", "").replace("₹", "").strip()
        try:
            return float(cleaned)
        except ValueError:
            return None
    return None


def _pick_numeric(
    payload: dict[str, Any], keys: tuple[str, ...]
) -> tuple[str | None, float | None]:
    for key in keys:
        if key in payload:
            v = _to_float(payload[key])
            if v is not None:
                return key, v
    for nest in ("data", "result", "quote"):
        sub = payload.get(nest)
        if isinstance(sub, dict):
            k, v = _pick_numeric(sub, keys)
            if v is not None:
                return k, v
    return None, None


def _extract_ca_warnings(symbol: str, payload: dict[str, Any]) -> list[str]:
    warnings: list[str] = []
    if payload.get("error"):
        warnings.append(
            f"Corporate action check unavailable for {symbol}; raw prices may be unadjusted."
        )
        return warnings
    events = payload.get("actions") or payload.get("events") or payload.get("data") or []
    if isinstance(events, list):
        for ev in events:
            if not isinstance(ev, dict):
                continue
            action_type = str(ev.get("actionType") or ev.get("action_type") or "").upper()
            if action_type in {"SPLIT", "BONUS", "DEMERGER", "RIGHTS"}:
                ex_date = ev.get("exDate") or ev.get("ex_date") or "unknown"
                purpose = ev.get("purpose") or action_type
                factor = ev.get("adjustmentFactor")
                suffix = f" (adjustment factor {factor})" if factor is not None else ""
                warnings.append(
                    f"{symbol} has {action_type} corporate action on {ex_date}: "
                    f"{purpose}{suffix}. Raw prices may be unadjusted."
                )
    return warnings


def _extract_ca_claims(res: dict[str, Any]) -> list[Claim]:
    """Attach corporate-action adjustment factors & ex-dates as verifiable Claims."""
    out: list[Claim] = []
    payload = res.get("payload") or {}
    sym = str(res.get("arguments", {}).get("symbol", "")).upper()
    events = payload.get("actions") or payload.get("events") or payload.get("data") or []
    if not isinstance(events, list):
        return out
    for ev in events:
        if not isinstance(ev, dict):
            continue
        action_type = str(ev.get("actionType") or ev.get("action_type") or "").upper()
        if action_type in {"SPLIT", "BONUS", "DEMERGER", "RIGHTS"}:
            ex_date = str(ev.get("exDate") or ev.get("ex_date") or "")
            factor = _to_float(ev.get("adjustmentFactor"))
            out.append(
                Claim(
                    text=f"{sym} {action_type} ex-date {ex_date} (factor {factor})",
                    value=factor,
                    unit="factor",
                    symbol=sym,
                    source=_source(res, "adjustmentFactor", ex_date or None),
                )
            )
    return out


def build_analytics(intent: str, tool_results: list[dict[str, Any]]) -> AnalyticsBundle:
    """Transform raw MCP tool call envelopes into grounded Claims + deterministic summary."""
    bundle = AnalyticsBundle()

    # Collect corporate-action notices first so every historical comparison cites them.
    ca_warnings: list[str] = []
    for res in tool_results:
        if res.get("tool") == "get_corporate_actions" and intent != "corporate_actions":
            sym = str(res.get("arguments", {}).get("symbol", ""))
            payload = res.get("payload") or {}
            if isinstance(payload, dict):
                ca_warnings.extend(_extract_ca_warnings(sym, payload))
                bundle.claims.extend(_extract_ca_claims(res))
    bundle.warnings.extend(ca_warnings)

    if intent in {"compare_stocks_range", "single_symbol_range"}:
        by_symbol: dict[str, list[dict[str, Any]]] = {}
        for res in tool_results:
            if res.get("tool") == "get_ltp_by_date":
                sym = str(res.get("arguments", {}).get("symbol", "")).upper()
                by_symbol.setdefault(sym, []).append(res)

        ranked: list[tuple[str, float, float, float, str, str]] = []
        for sym, entries in by_symbol.items():
            entries.sort(key=lambda e: str(e.get("arguments", {}).get("date", "")))
            if len(entries) < 2:
                bundle.symbol_status.append(
                    SymbolStatus(symbol=sym, status="partial", detail="Missing start or end quote")
                )
                continue
            start_e, end_e = entries[0], entries[-1]
            start_p = start_e.get("payload") or {}
            end_p = end_e.get("payload") or {}
            s_field, s_val = _pick_numeric(
                start_p, ("close", "ltp", "closePrice", "lastPrice", "data")
            )
            e_field, e_val = _pick_numeric(
                end_p, ("close", "ltp", "closePrice", "lastPrice", "data")
            )
            if (
                s_val is None
                or e_val is None
                or s_val == 0
                or start_p.get("error")
                or end_p.get("error")
            ):
                detail = str(start_p.get("error") or end_p.get("error") or "Price field missing")
                bundle.symbol_status.append(SymbolStatus(symbol=sym, status="error", detail=detail))
                continue
            s_asof = str(
                start_p.get("date") or start_e.get("as_of") or start_e["arguments"].get("date")
            )
            e_asof = str(end_p.get("date") or end_e.get("as_of") or end_e["arguments"].get("date"))
            pct = round(((e_val - s_val) / s_val) * 100.0, 2)
            bundle.claims.append(
                Claim(
                    text=f"{sym} close on {s_asof}: {round(s_val, 2)} INR",
                    value=round(s_val, 2),
                    unit="INR",
                    symbol=sym,
                    source=_source(start_e, s_field or "close", s_asof),
                )
            )
            bundle.claims.append(
                Claim(
                    text=f"{sym} close on {e_asof}: {round(e_val, 2)} INR",
                    value=round(e_val, 2),
                    unit="INR",
                    symbol=sym,
                    source=_source(end_e, e_field or "close", e_asof),
                )
            )
            bundle.claims.append(
                Claim(
                    text=f"{sym} price return from {s_asof} to {e_asof}: {pct:+.2f}%",
                    value=pct,
                    unit="percent",
                    symbol=sym,
                    source=_source(end_e, f"computed_return_pct({s_field or 'close'})", e_asof),
                )
            )
            bundle.symbol_status.append(SymbolStatus(symbol=sym, status="ok", as_of=e_asof))
            ranked.append((sym, pct, round(s_val, 2), round(e_val, 2), s_asof, e_asof))

        if not ranked:
            bundle.confidence = "none"
            bundle.deterministic_answer = ""
            return bundle

        ranked.sort(key=lambda item: item[1], reverse=True)
        if len(ranked) == 1:
            sym, pct, s_val, e_val, s_asof, e_asof = ranked[0]
            lines = [
                f"{sym} changed {pct:+.2f}% from {s_val} INR ({s_asof}) to {e_val} INR ({e_asof})."
            ]
        else:
            leader = ranked[0]
            lines = [
                f"Over the requested window, {leader[0]} grew the most at {leader[1]:+.2f}% "
                f"(from {leader[2]} INR on {leader[4]} to {leader[3]} INR on {leader[5]})."
            ]
            lines.append("Ranking (best to worst):")
            for rank, (sym, pct, s_val, e_val, s_asof, e_asof) in enumerate(ranked, start=1):
                lines.append(
                    f"{rank}. {sym}: {pct:+.2f}% ({s_val} INR on {s_asof} to {e_val} INR on {e_asof})"
                )
        failed_syms = [s.symbol for s in bundle.symbol_status if s.status != "ok"]
        if failed_syms:
            bundle.confidence = "medium"
            lines.append(f"Unavailable symbols: {', '.join(failed_syms)}.")
        if ca_warnings:
            lines.extend(ca_warnings)
        bundle.deterministic_answer = "\n".join(lines)
        return bundle

    if intent == "ltp_by_date" or intent == "multi_symbol_date_lookup":
        lines = []
        for res in tool_results:
            if res.get("tool") != "get_ltp_by_date":
                continue
            sym = str(res.get("arguments", {}).get("symbol", "")).upper()
            payload = res.get("payload") or {}
            field_name, price = _pick_numeric(
                payload, ("close", "ltp", "closePrice", "lastPrice", "data")
            )
            if price is None or payload.get("error"):
                bundle.symbol_status.append(
                    SymbolStatus(
                        symbol=sym,
                        status="error",
                        detail=str(payload.get("error") or "Missing close"),
                    )
                )
                continue
            as_of = str(payload.get("date") or res.get("as_of") or res["arguments"].get("date"))
            rounded = round(price, 2)
            bundle.claims.append(
                Claim(
                    text=f"{sym} close price on {as_of} was {rounded} INR",
                    value=rounded,
                    unit="INR",
                    symbol=sym,
                    source=_source(res, field_name or "close", as_of),
                )
            )
            bundle.symbol_status.append(SymbolStatus(symbol=sym, status="ok", as_of=as_of))
            lines.append(f"{sym} closed at {rounded} INR on {as_of}.")
        bundle.deterministic_answer = "\n".join(lines)
        bundle.confidence = "high" if lines else "none"
        return bundle

    if intent == "live_quote":
        res = tool_results[0]
        payload = res.get("payload") or {}
        sym = str(res.get("arguments", {}).get("symbol", "")).upper()
        if payload.get("error"):
            bundle.symbol_status.append(
                SymbolStatus(symbol=sym, status="error", detail=str(payload["error"]))
            )
            bundle.confidence = "none"
            return bundle
        raw_stock = payload.get("stock")
        quote_obj: dict[str, Any] = raw_stock if isinstance(raw_stock, dict) else payload
        ltp_f, ltp = _pick_numeric(
            quote_obj, ("lastTradedPrice", "ltp", "lastPrice", "close", "price")
        )
        chg_f, chg = _pick_numeric(quote_obj, ("change", "net_price", "netChange"))
        pct_f, pct_live = _pick_numeric(
            quote_obj, ("perChange", "percChange", "pChange", "pctChange")
        )
        as_of = str(
            quote_obj.get("latestTimestamp") or payload.get("updatedAt") or res.get("as_of") or ""
        )
        if ltp is None:
            bundle.symbol_status.append(
                SymbolStatus(symbol=sym, status="empty", detail="No LTP field")
            )
            bundle.confidence = "none"
            return bundle
        ltp_r = round(ltp, 2)
        summary = f"{sym} latest quote (as of {as_of or 'latest available'}): {ltp_r} INR"
        bundle.claims.append(
            Claim(
                text=f"{sym} LTP: {ltp_r} INR",
                value=ltp_r,
                unit="INR",
                symbol=sym,
                source=_source(res, ltp_f or "lastTradedPrice", as_of),
            )
        )
        if chg is not None:
            chg_r = round(chg, 2)
            bundle.claims.append(
                Claim(
                    text=f"{sym} change: {chg_r} INR",
                    value=chg_r,
                    unit="INR",
                    symbol=sym,
                    source=_source(res, chg_f or "change", as_of),
                )
            )
            summary += f", change {chg_r:+.2f} INR"
        if pct_live is not None:
            pct_r = round(pct_live, 2)
            bundle.claims.append(
                Claim(
                    text=f"{sym} % change: {pct_r}%",
                    value=pct_r,
                    unit="percent",
                    symbol=sym,
                    source=_source(res, pct_f or "perChange", as_of),
                )
            )
            summary += f" ({pct_r:+.2f}%)"
        summary += "."
        bundle.symbol_status.append(SymbolStatus(symbol=sym, status="ok", as_of=as_of))
        bundle.deterministic_answer = summary
        return bundle

    if intent == "index_live":
        res = tool_results[0]
        payload = res.get("payload") or {}
        raw_idx = payload.get("index")
        idx_obj: dict[str, Any] = raw_idx if isinstance(raw_idx, dict) else payload
        name = str(idx_obj.get("indexName") or res.get("arguments", {}).get("indexName", ""))
        last_f, last_val = _pick_numeric(idx_obj, ("last", "close", "lastPrice"))
        chg_f, chg_val = _pick_numeric(idx_obj, ("change", "netChange"))
        pct_f, pct_val = _pick_numeric(idx_obj, ("percChange", "perChange", "pChange"))
        as_of = str(
            idx_obj.get("timeVal") or payload.get("nseTimestamp") or payload.get("updatedAt") or ""
        )
        if last_val is None or payload.get("error"):
            bundle.confidence = "none"
            return bundle
        last_r = round(last_val, 2)
        summary = f"Data from cm_get_index_quote — {name} (as of {as_of or 'latest'}): {last_r}"
        bundle.claims.append(
            Claim(
                text=f"{name} last: {last_r}",
                value=last_r,
                unit="points",
                symbol=name,
                source=_source(res, last_f or "last", as_of),
            )
        )
        if chg_val is not None:
            chg_r = round(chg_val, 2)
            bundle.claims.append(
                Claim(
                    text=f"{name} change: {chg_r}",
                    value=chg_r,
                    unit="points",
                    symbol=name,
                    source=_source(res, chg_f or "change", as_of),
                )
            )
            summary += f", change {chg_r:+.2f}"
        if pct_val is not None:
            pct_r = round(pct_val, 2)
            bundle.claims.append(
                Claim(
                    text=f"{name} % change: {pct_r}%",
                    value=pct_r,
                    unit="percent",
                    symbol=name,
                    source=_source(res, pct_f or "percChange", as_of),
                )
            )
            summary += f" ({pct_r:+.2f}%)"
        bundle.deterministic_answer = summary + "."
        return bundle

    if intent == "moving_average":
        res = tool_results[0]
        payload = res.get("payload") or {}
        sym = str(res.get("arguments", {}).get("symbol", "")).upper()
        days = res.get("arguments", {}).get("days", 50)
        f_name, val = _pick_numeric(payload, ("sma", "moving_average", "data", "value"))
        if val is None or payload.get("error"):
            bundle.symbol_status.append(
                SymbolStatus(
                    symbol=sym, status="error", detail=str(payload.get("error") or "Missing SMA")
                )
            )
            bundle.confidence = "none"
            return bundle
        val_r = round(val, 2)
        bundle.claims.append(
            Claim(
                text=f"{sym} {days}-day moving_average: {val_r} INR",
                value=val_r,
                unit="INR",
                symbol=sym,
                source=_source(res, f_name or "data"),
            )
        )
        bundle.symbol_status.append(SymbolStatus(symbol=sym, status="ok", as_of=res.get("as_of")))
        bundle.deterministic_answer = (
            f"{sym} {days}-day moving_average is {val_r} INR (source: moving_average)."
        )
        return bundle

    if intent == "compare_stocks":
        res_opt = next((r for r in tool_results if r.get("tool") == "compare_stocks"), None)
        if res_opt is None:
            bundle.confidence = "none"
            return bundle
        res = res_opt
        payload = res.get("payload") or {}
        if payload.get("error"):
            bundle.confidence = "none"
            return bundle
        rows = (
            payload.get("comparison")
            or payload.get("results")
            or payload.get("stocks")
            or payload.get("data")
            or []
        )
        if not isinstance(rows, list) or not rows:
            bundle.confidence = "none"
            return bundle
        lines = []
        for idx, row in enumerate(rows, start=1):
            if not isinstance(row, dict):
                continue
            sym = str(row.get("symbol", "")).upper()
            ret = _to_float(row.get("return_pct") or row.get("returnPct") or row.get("pct_change"))
            dd = _to_float(
                row.get("max_drawdown") or row.get("max_drawdown_pct") or row.get("maxDrawdown")
            )
            as_of_s = str(payload.get("to_date") or res.get("as_of") or "")
            if ret is not None:
                ret_r = round(ret, 2)
                bundle.claims.append(
                    Claim(
                        text=f"{sym} return: {ret_r}%",
                        value=ret_r,
                        unit="percent",
                        symbol=sym,
                        source=_source(res, "return_pct", as_of_s),
                    )
                )
                line = f"{idx}. {sym}: {ret_r:+.2f}%"
                if dd is not None:
                    dd_r = round(dd, 2)
                    bundle.claims.append(
                        Claim(
                            text=f"{sym} max drawdown: {dd_r}%",
                            value=dd_r,
                            unit="percent",
                            symbol=sym,
                            source=_source(res, "max_drawdown", as_of_s),
                        )
                    )
                    line += f" (max drawdown {dd_r:.2f}%)"
                lines.append(line)
                bundle.symbol_status.append(SymbolStatus(symbol=sym, status="ok", as_of=as_of_s))
        if lines:
            header = "Stock comparison (ranked best to worst):"
            bundle.deterministic_answer = "\n".join([header, *lines, *ca_warnings])
        else:
            bundle.confidence = "none"
        return bundle

    # Generic structured extractor for remaining tools (price_performance, 52w, SMA, volatility,
    # movers, volume, breadth, mood, indices, corporate_actions, bulk_quote, status).
    return _build_generic_claims(tool_results, ca_warnings)


def _extract_scalar_claims(
    obj: Any,
    call_res: dict[str, Any],
    prefix: str,
    claims: list[Claim],
    max_claims: int = 24,
) -> None:
    if len(claims) >= max_claims:
        return
    if isinstance(obj, dict):
        sym = (
            str(obj.get("symbol") or call_res.get("arguments", {}).get("symbol") or "").upper()
            or None
        )
        for k, v in obj.items():
            if len(claims) >= max_claims:
                return
            if k in {"raw", "disclaimer", "instructions", "method", "text"}:
                continue
            path = f"{prefix}.{k}" if prefix else k
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                num = round(float(v), 4) if abs(float(v)) < 1 else round(float(v), 2)
                unit = (
                    "percent"
                    if any(t in k.lower() for t in ("pct", "perc", "percent", "return", "change_p"))
                    else None
                )
                sym_tag = f"{sym} " if sym and sym.lower() not in path.lower() else ""
                claims.append(
                    Claim(
                        text=f"{sym_tag}{path}: {num}{'%' if unit == 'percent' else ''}",
                        value=num,
                        unit=unit,
                        symbol=sym,
                        source=_source(call_res, path),
                    )
                )
            elif isinstance(v, (dict, list)):
                _extract_scalar_claims(v, call_res, path, claims, max_claims)
    elif isinstance(obj, list):
        for idx, item in enumerate(obj[:5]):
            if len(claims) >= max_claims:
                return
            _extract_scalar_claims(item, call_res, f"{prefix}[{idx}]", claims, max_claims)


def _build_generic_claims(
    tool_results: list[dict[str, Any]], ca_warnings: list[str]
) -> AnalyticsBundle:
    bundle = AnalyticsBundle(warnings=ca_warnings)
    primary_results = [r for r in tool_results if r.get("tool") != "get_corporate_actions"]
    if not primary_results:
        primary_results = tool_results

    summary_lines: list[str] = []
    for res in primary_results:
        tool_name = str(res.get("tool", ""))
        payload = res.get("payload") or {}
        if isinstance(payload, dict) and payload.get("error"):
            sym = str(res.get("arguments", {}).get("symbol", "") or tool_name)
            bundle.symbol_status.append(
                SymbolStatus(symbol=sym, status="error", detail=str(payload["error"]))
            )
            continue

        _extract_scalar_claims(payload, res, "", bundle.claims, max_claims=24)
        as_of = res.get("as_of")
        sym = res.get("arguments", {}).get("symbol")
        if sym:
            bundle.symbol_status.append(
                SymbolStatus(symbol=str(sym).upper(), status="ok", as_of=as_of)
            )
        elif tool_name == "get_bulk_quote" and isinstance(payload, dict):
            rows = payload.get("quotes") or payload.get("data") or []
            if isinstance(rows, list):
                for row in rows:
                    if isinstance(row, dict) and row.get("symbol"):
                        bundle.symbol_status.append(
                            SymbolStatus(
                                symbol=str(row["symbol"]).upper(),
                                status="ok",
                                as_of=str(row.get("date") or as_of or ""),
                            )
                        )

        if tool_name == "get_corporate_actions":
            events = payload.get("actions") or payload.get("events") or payload.get("data") or []
            if isinstance(events, list):
                bundle.claims.append(
                    Claim(
                        text=f"{sym or 'Symbol'} corporate action event count: {len(events)}",
                        value=len(events),
                        unit="count",
                        symbol=str(sym).upper() if sym else None,
                        source=_source(res, "count"),
                    )
                )
                if not events:
                    summary_lines.append(
                        f"No corporate actions found for {sym or 'the symbol'}."
                    )
                else:
                    summary_lines.append(
                        f"Corporate actions for {sym or 'the symbol'} ({len(events)} events):"
                    )
                    for ev in events[:5]:
                        if isinstance(ev, dict):
                            ex_d = str(ev.get("exDate") or "n/a")
                            bundle.claims.append(
                                Claim(
                                    text=f"{sym} {ev.get('actionType', 'OTHER')} on {ex_d}",
                                    value=_to_float(ev.get("adjustmentFactor")),
                                    unit="factor",
                                    symbol=str(sym).upper() if sym else None,
                                    source=_source(res, "exDate", ex_d),
                                )
                            )
                            summary_lines.append(
                                f"- {ex_d}: {ev.get('actionType', 'OTHER')}"
                            )
            continue

        as_of_label = f" (as of {as_of})" if as_of else ""
        summary_lines.append(f"Data from {tool_name}{as_of_label}:")

    if bundle.claims:
        for c in bundle.claims[:12]:
            summary_lines.append(f"- {c.text}")
        if ca_warnings:
            summary_lines.extend(ca_warnings)
        bundle.deterministic_answer = "\n".join(summary_lines)
        bundle.confidence = "high"
    elif summary_lines:
        bundle.deterministic_answer = "\n".join([*summary_lines, *ca_warnings])
        bundle.confidence = "medium"
    else:
        bundle.confidence = "none"
    return bundle

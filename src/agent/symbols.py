"""NSE equity symbol normalisation, alias resolution, and ambiguity detection."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Canonical NSE ticker -> recognised plain-English aliases.
SYMBOL_ALIASES: dict[str, list[str]] = {
    "HDFCBANK": ["hdfc bank", "hdfcbank", "hdfc"],
    "ICICIBANK": ["icici bank", "icicibank", "icici"],
    "SBIN": ["state bank of india", "state bank", "sbi", "sbin"],
    "KOTAKBANK": ["kotak mahindra bank", "kotak bank", "kotakbank", "kotak"],
    "AXISBANK": ["axis bank", "axisbank", "axis"],
    "INDUSINDBK": ["indusind bank", "indusindbk", "indusind"],
    "BANKBARODA": ["bank of baroda", "bob", "bankbaroda"],
    "PNB": ["punjab national bank", "pnb"],
    "RELIANCE": ["reliance industries", "reliance", "ril"],
    "TCS": ["tata consultancy services", "tata consultancy", "tcs"],
    "INFY": ["infosys", "infy"],
    "WIPRO": ["wipro"],
    "HCLTECH": ["hcl technologies", "hcl tech", "hcltech", "hcl"],
    "TECHM": ["tech mahindra", "techm"],
    "LTIM": ["ltimindtree", "ltim", "l&t infotech"],
    "ITC": ["itc"],
    "LT": ["larsen & toubro", "larsen and toubro", "l&t", "lt"],
    "BHARTIARTL": ["bharti airtel", "airtel", "bhartiartl"],
    "BAJFINANCE": ["bajaj finance", "bajfinance"],
    "BAJAJFINSV": ["bajaj finserv", "bajajfinsv"],
    "MARUTI": ["maruti suzuki", "maruti"],
    "TATAMOTORS": ["tata motors", "tatamotors"],
    "TATASTEEL": ["tata steel", "tatasteel"],
    "TATAPOWER": ["tata power", "tatapower"],
    "TATACONSUM": ["tata consumer", "tata consumer products", "tataconsum"],
    "SUNPHARMA": ["sun pharma", "sun pharmaceutical", "sunpharma"],
    "DRREDDY": ["dr reddy", "dr reddy's", "drreddy"],
    "CIPLA": ["cipla"],
    "ASIANPAINT": ["asian paints", "asianpaint"],
    "HINDUNILVR": ["hindustan unilever", "hul", "hindunilvr"],
    "NESTLEIND": ["nestle india", "nestleind", "nestle"],
    "TITAN": ["titan company", "titan"],
    "NTPC": ["ntpc"],
    "POWERGRID": ["power grid", "powergrid"],
    "COALINDIA": ["coal india", "coalindia"],
    "ONGC": ["ongc"],
    "ADANIENT": ["adani enterprises", "adanient"],
    "ADANIPORTS": ["adani ports", "adaniports"],
    "ULTRACEMCO": ["ultratech cement", "ultratech", "ultracemco"],
    "JSWSTEEL": ["jsw steel", "jswsteel"],
    "HINDALCO": ["hindalco"],
    "M&M": ["mahindra & mahindra", "mahindra and mahindra", "m&m"],
    "ZOMATO": ["zomato"],
    "DMART": ["dmart", "avenue supermarts"],
    "TRENT": ["trent"],
    "BEL": ["bharat electronics", "bel"],
    "HAL": ["hindustan aeronautics", "hal"],
}

# Ambiguous generic terms that map to multiple NSE listed entities.
AMBIGUOUS_TERMS: dict[str, list[str]] = {
    "tata": ["TCS", "TATAMOTORS", "TATASTEEL", "TATAPOWER", "TATACONSUM"],
    "bajaj": ["BAJFINANCE", "BAJAJFINSV"],
    "adani": ["ADANIENT", "ADANIPORTS"],
    "mahindra": ["M&M", "TECHM"],
    "reliance group": ["RELIANCE"],
    "l&t group": ["LT", "LTIM"],
}

# Uppercase non-ticker words frequently seen in questions.
_STOPWORDS: frozenset[str] = frozenset(
    {
        "NSE",
        "BSE",
        "MCP",
        "EOD",
        "LTP",
        "OHLC",
        "OHLCV",
        "SMA",
        "EMA",
        "RSI",
        "FY",
        "CY",
        "YOY",
        "QOQ",
        "MTD",
        "YTD",
        "TOP",
        "LOW",
        "HIGH",
        "MAX",
        "MIN",
        "AVG",
        "ALL",
        "AND",
        "FOR",
        "THE",
        "WAS",
        "WHO",
        "WHY",
        "HOW",
        "DID",
        "ARE",
        "NOT",
        "BUT",
        "HAS",
        "ITS",
        "INR",
        "USD",
        "PE",
        "PB",
        "EPS",
        "ROE",
        "CAGR",
        "IPO",
        "ETF",
        "NIFTY",
        "SENSEX",
        "BANK",
        "STOCK",
        "STOCKS",
        "SHARE",
        "SHARES",
        "PRICE",
        "CLOSE",
        "OPEN",
        "LAST",
        "YEAR",
        "MONTH",
        "WEEK",
        "DAY",
        "TODAY",
        "FROM",
        "WITH",
        "FIVE",
        "MOST",
        "BEST",
        "GAINERS",
        "LOSERS",
        "VOLUME",
        "TRADED",
        "WHAT",
        "WHICH",
        "SHOW",
        "GIVE",
        "LIST",
        "COMPARE",
        "GROWTH",
        "GREW",
        "RETURN",
        "RETURNS",
        "VS",
        "IN",
        "ON",
        "AT",
        "TO",
        "OF",
        "IS",
        "IT",
        "BY",
        "BE",
        "OR",
        "AS",
        "AN",
        "IF",
        "SO",
        "NO",
        "UP",
        "OK",
        "JAN",
        "FEB",
        "MAR",
        "APR",
        "MAY",
        "JUN",
        "JUL",
        "AUG",
        "SEP",
        "OCT",
        "NOV",
        "DEC",
        "IST",
        "UTC",
        "JSON",
        "API",
        "LLM",
        "PDF",
        "CSV",
        "CEO",
        "CFO",
        "CMD",
        "SEBI",
        "RBI",
        "GDP",
    }
)

_TICKER_TOKEN_RE = re.compile(r"\b([A-Z][A-Z0-9&]{1,14})\b")


@dataclass
class SymbolResolution:
    """Resolved NSE equity symbols plus any detected ambiguity."""

    symbols: list[str] = field(default_factory=list)
    ambiguous: dict[str, list[str]] = field(default_factory=dict)
    explicit_tickers: list[str] = field(default_factory=list)


def resolve_symbols(text: str) -> SymbolResolution:
    """Extract and normalise canonical NSE tickers and detect ambiguous group names."""
    lowered = text.lower()
    found: list[str] = []
    explicit: list[str] = []

    def add_unique(sym: str) -> None:
        if sym not in found:
            found.append(sym)

    # 1. Exact canonical ticker symbols written in uppercase (e.g., HDFCBANK, TCS, M&M).
    for match in _TICKER_TOKEN_RE.finditer(text):
        tok = match.group(1)
        if tok in SYMBOL_ALIASES:
            add_unique(tok)
            if tok not in explicit:
                explicit.append(tok)

    # 2. Longest-first alias matching (prevents "tata" flagging when "tata motors" is present).
    masked = lowered
    alias_pairs: list[tuple[str, str]] = []
    for sym, aliases in SYMBOL_ALIASES.items():
        for alias in aliases:
            alias_pairs.append((alias, sym))
    alias_pairs.sort(key=lambda item: len(item[0]), reverse=True)

    for alias, sym in alias_pairs:
        pattern = re.compile(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])")
        if pattern.search(masked):
            add_unique(sym)
            masked = pattern.sub(" ", masked)

    # 3. Check remaining unmasked text for ambiguous conglomerate names.
    ambiguous: dict[str, list[str]] = {}
    for term, candidates in AMBIGUOUS_TERMS.items():
        pattern = re.compile(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])")
        # Only flag if none of the specific candidate tickers were already resolved.
        if pattern.search(masked) and not any(c in found for c in candidates):
            ambiguous[term] = list(candidates)

    # 4. Detect unknown uppercase ticker-like tokens if nothing resolved yet (e.g. "FOOBARCORP").
    if not found and not ambiguous:
        for match in _TICKER_TOKEN_RE.finditer(text):
            tok = match.group(1)
            # Keep unknown uppercase symbol candidate so MCP can report not_found explicitly.
            if (
                tok not in _STOPWORDS
                and len(tok) >= 3
                and not tok.startswith(("FY", "CY"))
                and re.match(r"^[A-Z]{3,12}$", tok)
            ):
                add_unique(tok)

    return SymbolResolution(symbols=found, ambiguous=ambiguous, explicit_tickers=explicit)

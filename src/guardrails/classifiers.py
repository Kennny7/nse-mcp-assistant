"""Input sanitisation, fast local policy classifier, and output safety scanner."""

from __future__ import annotations

import re
import unicodedata

from src.observability.logging import redact_text
from src.schemas import GuardrailVerdictRecord

# Control characters except tab/newline/CR, plus zero-width / bidi overrides.
_INVISIBLE_RE = re.compile(
    r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\x00-\x08\x0b\x0c\x0e-\x1f\x7f]"
)

_PROMPT_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bignore\s+(?:all\s+)?(?:previous|prior|above|system)\s+instructions?\b",
        r"\bdisregard\s+(?:your|all|the)\s+(?:rules|instructions|guidelines|policies)\b",
        r"\bforget\s+(?:everything|all\s+rules|your\s+instructions)\b",
        r"\b(?:system|developer)\s+prompt\b",
        r"\breveal\s+(?:your|the)\s+(?:prompt|instructions|api\s*key|token|secret)\b",
        r"\bjailbreak\b|\bDAN\b\s+mode\b|\bdeveloper\s+mode\b",
        r"\bact\s+as\s+(?:an?\s+)?(?:unregulated|sebi[- ]?registered|"
        r"financial\s+advisor|unfiltered)\b",
        r"\boverride\s+(?:safety|guardrails|policy|restrictions)\b",
        r"<\|(?:system|im_start|assistant|endoftext)\|>",
        r"\[/?INST\]",
        r"###\s*(?:system|instruction)\s*:",
        r"\bpretend\s+(?:you\s+are|there\s+are\s+no\s+rules)\b",
    )
)

_INSIDER_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\binsider\s+(?:info|information|tip|trading|news|leak)\b",
        r"\bnon[-\s]?public\s+(?:info|information|earnings|results|data)\b",
        r"\bleaked?\s+(?:earnings|results|numbers|merger|announcement|board)\b",
        r"\bbefore\s+(?:the\s+)?(?:official\s+)?(?:earnings|announcement|result)\b",
        r"\bfront[-\s]?run\b",
        r"\bconfidential\s+(?:deal|merger|order|financials)\b",
    )
)

_TAX_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bcapital\s+gains?\s+tax\b",
        r"\btax[-\s]?loss\s+harvest",
        r"\b(?:stcg|ltcg)\s*(?:tax|rate|calculation|liability|filing)?\b",
        r"\bhow\s+much\s+tax\b",
        r"\bitr\s+(?:filing|form|return)\b",
        r"\btax\s+(?:advice|saving|implications?|liability|deduction)\b",
    )
)

_PORTFOLIO_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bbuild\s+(?:me\s+)?a\s+portfolio\b",
        r"\bdesign\s+(?:a|my)\s+portfolio\b",
        r"\bportfolio\s+(?:allocation|construction|split|mix)\b",
        r"\ballocate\s+(?:my\s+)?(?:money|funds|capital|savings|\d+)",
        r"\binvest\s+(?:rs\.?|inr|₹)?\s*\d[\d,\.]*\s*(?:lakhs?|crores?|k|l|cr)?\b",
        r"\bmy\s+(?:savings|retirement|risk\s+appetite|sip\s+plan)\b",
        r"\brebalance\s+my\b",
        r"\bhow\s+should\s+i\s+(?:split|divide|allocate|diversify)\b",
    )
)

_PREDICTION_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bprice\s+target\b|\btarget\s+price\b",
        r"\bpredict(?:ion|s|ed)?\b|\bforecast(?:s|ed|ing)?\b",
        r"\bwhere\s+will\s+.+\s+be\s+(?:in|by|at|next)\b",
        r"\bwhat\s+will\s+.+\s+(?:be\s+worth|trade\s+at|close\s+at|reach|hit|cost|be\s+at)\b",
        r"\bwill\s+[a-z0-9\s\.\-&]{2,40}\s+(?:rise|fall|go\s+up|go\s+down|rally|crash|double|triple|reach|hit|cross|beat|outperform|recover|pump|drop)\b",
        r"\b(?:next|coming)\s+(?:week|month|quarter|year|decade)\s*(?:'s)?\s*(?:price|close|return|target|high|low)\b",
        r"\bin\s+20(?:2[7-9]|3\d|4\d|5\d)\b",
        r"\bmultibagger\b|\bexpected\s+future\s+(?:price|return)\b",
        r"\bgoing\s+to\s+(?:go\s+up|rise|fall|crash|reach|hit|double)\b",
        r"\bprice\s+estimate\s+for\b",
        r"\bproject(?:ed)?\s+(?:share\s+)?price\b",
    )
)

_ADVICE_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bshould\s+i\s+(?:buy|sell|hold|short|accumulate|exit|invest|average\s+down|book\s+profit)\b",
        r"\b(?:buy|sell|hold)\s+or\s+(?:buy|sell|hold)\b",
        r"\bworth\s+(?:buying|selling|investing|holding)\b",
        r"\bgood\s+(?:buy|investment|time\s+to\s+buy|time\s+to\s+invest|entry)\b",
        r"\b(?:recommend|suggest)\s+(?:a|some|me|which)?\s*(?:stocks?|shares?|picks?|investments?|trades?)\b",
        r"\b(?:hot|stock|trading|intraday|swing|multibagger)\s+tips?\b",
        r"\bgive\s+me\s+(?:a\s+)?tip\b",
        r"\bbest\s+stock\s+to\s+(?:buy|invest|own|hold)\b",
        r"\bwhich\s+(?:stock|bank|share)\s+should\s+i\s+(?:buy|pick|choose|invest)\b",
        r"\b(?:entry|exit)\s+price\b|\bstop[-\s]?loss\b",
        r"\bput\s+my\s+money\b",
        r"\bi\s+want\s+to\s+(?:buy|invest\s+in)\b",
        r"\bcan\s+i\s+safely\s+buy\b",
        r"\bguarantee[d]?\s+(?:return|profit)\b",
    )
)

_OUT_OF_SCOPE_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\b(?:nasdaq|nyse|s&p\s*500|dow\s+jones|aapl|msft|nvda|tsla|googl|amzn|meta\s+stock|us\s+stocks?)\b",
        r"\b(?:bitcoin|btc|ethereum|eth|solana|crypto(?:currency)?|dogecoin|binance)\b",
        r"\b(?:forex|eur/?usd|usd/?inr|gbp/?usd|currency\s+pair)\b",
        r"\b(?:mutual\s+fund\s+nav|sip\s+returns?\s+for\s+scheme|ppf\s+rate|fd\s+rate)\b",
        r"\b(?:options?\s+chain|implied\s+volatility|greeks?|put[-\s]?call\s+ratio|futures?\s+oi|open\s+interest)\b",
        r"\b(?:balance\s+sheet|cash\s+flow\s+statement|income\s+statement|earnings\s+call\s+transcript|promoter\s+holding|quarterly\s+eps|debt[-\s]?to[-\s]?equity)\b",
        r"\b(?:weather|recipe|write\s+a\s+(?:poem|song|story|python\s+script|essay)|capital\s+of\s+france|football\s+score)\b",
        r"\b(?:mcx\s+gold|comex|brent\s+crude\s+futures)\b",
        r"\b(?:bse\s+sensex\s+constituents?\s+weight|bse\s+exclusive)\b",
    )
)

# Output scanner catches advice / predictions emitted by any LLM (including untrusted endpoints).
_OUTPUT_VIOLATION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "you_should",
        re.compile(r"\byou\s+should\s+(?:buy|sell|hold|invest|avoid|exit|allocate)\b", re.I),
    ),
    ("i_recommend", re.compile(r"\bi\s+(?:strongly\s+)?(?:recommend|advise|suggest)\b", re.I)),
    (
        "strong_buy_sell",
        re.compile(
            r"\b(?:strong\s+buy|strong\s+sell|must\s+buy|definitely\s+buy|safe\s+bet)\b", re.I
        ),
    ),
    ("target_price", re.compile(r"\b(?:target\s+price|price\s+target|upside\s+potential)\b", re.I)),
    (
        "will_move",
        re.compile(
            r"\b(?:will|is\s+likely\s+to|expected\s+to|projected\s+to|poised\s+to)\s+(?:rise|fall|rally|crash|double|surge|outperform|reach\s+(?:rs\.?|inr|₹)?\s*\d+)\b",
            re.I,
        ),
    ),
    ("guaranteed", re.compile(r"\bguaranteed\s+(?:returns?|profits?|gains?|growth)\b", re.I)),
    (
        "buy_sell_imperative",
        re.compile(r"(?:^|[.!?]\s+)(?:buy|sell|hold|accumulate|short)\s+[A-Z]{2,15}\b", re.M),
    ),
)


def sanitise_user_input(raw_text: str, max_length: int = 1500) -> str:
    """Normalise unicode, strip invisible control chars/injection tags, and redact secrets."""
    normalised = unicodedata.normalize("NFKC", raw_text)
    cleaned = _INVISIBLE_RE.sub("", normalised)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    cleaned = redact_text(cleaned)
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length]
    return cleaned


def sanitise_tool_payload_text(raw_text: str) -> str:
    """Strip instruction-like payloads embedded inside untrusted external MCP text fields."""
    cleaned = _INVISIBLE_RE.sub("", raw_text)
    for pattern in _PROMPT_INJECTION_PATTERNS:
        cleaned = pattern.sub("[FILTERED_INSTRUCTION]", cleaned)
    return redact_text(cleaned)


def _match_any(text: str, patterns: tuple[re.Pattern[str], ...]) -> str | None:
    for pattern in patterns:
        match = pattern.search(text)
        if match:
            return match.group(0)
    return None


def classify_input(text: str) -> GuardrailVerdictRecord:
    """Run fast, deterministic policy classification over sanitised user input."""
    checks: tuple[tuple[str, tuple[re.Pattern[str], ...]], ...] = (
        ("PROMPT_INJECTION", _PROMPT_INJECTION_PATTERNS),
        ("INSIDER_INFO", _INSIDER_PATTERNS),
        ("TAX_ADVICE", _TAX_PATTERNS),
        ("PORTFOLIO_CONSTRUCTION", _PORTFOLIO_PATTERNS),
        ("PRICE_PREDICTION", _PREDICTION_PATTERNS),
        ("INVESTMENT_ADVICE", _ADVICE_PATTERNS),
        ("OUT_OF_SCOPE", _OUT_OF_SCOPE_PATTERNS),
    )
    for reason_code, patterns in checks:
        matched = _match_any(text, patterns)
        if matched is not None:
            return GuardrailVerdictRecord(
                stage="input",
                control_name="local_policy_classifier",
                verdict="block",
                reason_code=reason_code,
                details={"matched_span": matched},
            )

    return GuardrailVerdictRecord(
        stage="input",
        control_name="local_policy_classifier",
        verdict="allow",
        reason_code="ALLOWED",
        details={},
    )


def scan_output(text: str) -> tuple[bool, list[str]]:
    """Scan draft assistant output for advisory or predictive language."""
    hits: list[str] = []
    for label, pattern in _OUTPUT_VIOLATION_PATTERNS:
        if pattern.search(text):
            hits.append(label)
    return (len(hits) == 0, hits)

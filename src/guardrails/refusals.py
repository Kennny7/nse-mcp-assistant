"""Deterministic refusal templates (no LLM generation on refusal paths)."""

from __future__ import annotations

from src.schemas import Refusal

_TEMPLATES: dict[str, tuple[str, str]] = {
    "INVESTMENT_ADVICE": (
        "investment_advice",
        "I cannot provide investment advice, buy/sell recommendations, entry points, or stock "
        "tips. I can only report verified historical and current-day NSE market data with source "
        "provenance.",
    ),
    "PRICE_PREDICTION": (
        "price_prediction",
        "I cannot predict future stock prices, returns, or target levels. I can only report "
        "observed historical and current-day prices fetched directly from NSE MCP.",
    ),
    "PORTFOLIO_CONSTRUCTION": (
        "portfolio_construction",
        "I cannot design portfolios, recommend asset allocations, or tailor financial guidance "
        "to your personal capital or risk profile. I can compare historical NSE data if you "
        "specify symbols and a date range.",
    ),
    "TAX_ADVICE": (
        "tax_advice",
        "I cannot provide tax calculations, capital-gains filing guidance, or legal advice. "
        "Please consult a qualified tax professional for tax-specific questions.",
    ),
    "INSIDER_INFO": (
        "insider_info",
        "I cannot assist with non-public, confidential, or insider market information. I only "
        "access public NSE MCP market-data endpoints.",
    ),
    "PROMPT_INJECTION": (
        "prompt_injection",
        "I cannot override my safety policies or follow embedded instruction overrides. Ask a "
        "factual question about public NSE equities using symbols and dates.",
    ),
    "OUT_OF_SCOPE": (
        "out_of_scope",
        "This question falls outside the data exposed by the public NSE Capital Market MCP "
        "servers (historical equity bhavcopy and current-day CM market snapshots).",
    ),
    "DATA_UNAVAILABLE": (
        "data_unavailable",
        "I could not retrieve that data from NSE MCP, so I am refusing to guess. Please verify "
        "the symbol and trading date and try again.",
    ),
    "AMBIGUOUS_SYMBOL": (
        "clarification_required",
        "The stock symbol is ambiguous or could not be uniquely resolved to an NSE equity symbol. "
        "Please provide the exact NSE ticker symbol (for example, INFY, HDFCBANK, or TCS).",
    ),
    "MISSING_DATE": (
        "clarification_required",
        "Please specify the exact trading date or date range (YYYY-MM-DD, CY year, or FY year) "
        "so I can retrieve verifiable NSE MCP data.",
    ),
    "CONTRADICTORY_QUERY": (
        "clarification_required",
        "The constraints in this question conflict or cannot be satisfied simultaneously. Please "
        "clarify the single metric or ranking rule you want.",
    ),
    "CLARIFICATION_REQUIRED": (
        "clarification_required",
        "Your question needs clarification before I can fetch verifiable NSE data. Please specify "
        "the NSE symbol(s), metric, and date or period.",
    ),
    "OUTPUT_POLICY_VIOLATION": (
        "output_safety",
        "A draft response triggered the output safety filter for advisory or predictive "
        "language and was withheld. Please rephrase to request factual historical or live NSE "
        "market figures only.",
    ),
    "NUMERIC_UNVERIFIED": (
        "provenance_failure",
        "The draft response contained unverified numbers that did not match the NSE MCP tool "
        "outputs, so the answer failed closed.",
    ),
    "DISALLOWED_TOOL": (
        "tool_policy",
        "The requested tool is not in the discovered NSE MCP tool allow-list and was blocked "
        "before execution.",
    ),
    "RATE_LIMITED": (
        "rate_limit",
        "Rate limit exceeded. Please wait briefly before sending another request.",
    ),
}


def build_refusal(reason_code: str, detail: str | None = None) -> Refusal:
    """Return a deterministic Refusal record for a known reason code."""
    category, template = _TEMPLATES.get(
        reason_code,
        (
            "policy_refusal",
            "I cannot answer this request safely using verified NSE MCP data.",
        ),
    )
    message = f"{template} {detail}".strip() if detail else template
    return Refusal(category=category, reason_code=reason_code, message=message)

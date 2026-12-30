"""Prometheus metrics definitions for API, MCP client, LLM router, and guardrails."""

from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram

REQUEST_COUNT = Counter(
    "nse_assistant_requests_total",
    "Total requests handled by endpoint and outcome",
    ["endpoint", "status", "outcome"],
)

REQUEST_LATENCY_S = Histogram(
    "nse_assistant_request_duration_seconds",
    "End-to-end request latency in seconds",
    ["endpoint", "outcome"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 20.0, 45.0, 90.0),
)

MCP_CALL_COUNT = Counter(
    "nse_mcp_calls_total",
    "NSE MCP tool calls by server, tool, and status",
    ["server", "tool", "status"],
)

MCP_CALL_LATENCY_S = Histogram(
    "nse_mcp_call_duration_seconds",
    "NSE MCP tool call duration in seconds",
    ["server", "tool"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 25.0),
)

LLM_CALL_COUNT = Counter(
    "nse_llm_calls_total",
    "LLM generation attempts by provider, model, and status",
    ["provider", "model", "status"],
)

LLM_CALL_LATENCY_S = Histogram(
    "nse_llm_call_duration_seconds",
    "LLM-only generation latency in seconds",
    ["provider", "model"],
    buckets=(0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 20.0, 45.0),
)

LLM_FALLBACK_TOTAL = Counter(
    "nse_llm_fallbacks_total",
    "Number of times execution fell back to a secondary/private endpoint",
    ["from_endpoint", "to_endpoint", "reason"],
)

LLM_ENDPOINT_HEALTHY = Gauge(
    "nse_llm_endpoint_healthy",
    "1 if LLM endpoint passed latest health probe and is not in cooldown, else 0",
    ["endpoint_id", "model", "trust_tier"],
)

LLM_TOKENS_TOTAL = Counter(
    "nse_llm_tokens_total",
    "LLM token usage reported by provider",
    ["provider", "model", "token_type"],
)

GUARDRAIL_VERDICTS_TOTAL = Counter(
    "nse_guardrail_verdicts_total",
    "Guardrail verdicts grouped by stage, control, and verdict",
    ["stage", "control", "verdict"],
)

NUMERIC_CLAIMS_CHECKED = Counter(
    "nse_numeric_claims_checked_total",
    "Numeric tokens checked by the provenance verifier",
    ["result"],
)

RATE_LIMIT_REJECTIONS = Counter(
    "nse_rate_limit_rejections_total",
    "Requests rejected by Redis rate limiter",
)

"""Shared Pydantic v2 API and domain schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

ConfidenceLevel = Literal["high", "medium", "low", "none"]
VerdictType = Literal["allow", "block", "rewrite", "clarify"]
TrustTier = Literal["public_api", "untrusted_last_resort", "deterministic"]


class ProvenanceSource(BaseModel):
    """Source attribution attached to every numeric claim."""

    server: str
    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    field: str
    as_of: str | None = None
    fetched_at: str
    raw_hash: str


class Claim(BaseModel):
    """Single verifiable factual or numeric claim grounded in NSE MCP data."""

    text: str
    value: float | int | str | None = None
    unit: str | None = None
    symbol: str | None = None
    source: ProvenanceSource


class Refusal(BaseModel):
    """Deterministic refusal or clarification entry."""

    category: str
    reason_code: str
    message: str


class SymbolStatus(BaseModel):
    """Per-symbol fetch outcome to make partial failures explicit."""

    symbol: str
    status: Literal["ok", "partial", "empty", "error", "not_found"]
    detail: str | None = None
    as_of: str | None = None


class GuardrailVerdictRecord(BaseModel):
    """Decision emitted by a single safety guardrail stage."""

    stage: Literal["input", "tool_policy", "numeric_verifier", "output", "rate_limit"]
    control_name: str
    verdict: VerdictType
    reason_code: str
    details: dict[str, Any] = Field(default_factory=dict)


class AskRequest(BaseModel):
    """Incoming request payload for POST /ask."""

    question: str = Field(..., min_length=1, max_length=1500)
    reference_date: str | None = Field(
        default=None,
        description="Optional ISO YYYY-MM-DD anchor date for relative phrases like 'last year'.",
    )
    model_override: str | None = Field(
        default=None,
        description="Optional explicit model identifier (primarily for evaluation runs).",
    )
    use_llm: bool = Field(
        default=True,
        description="If false, return deterministic provenance-backed synthesis only.",
    )


class ExecutionTraceStep(BaseModel):
    """Single step emitted by the orchestrator for the live execution trace panel."""

    step: int
    stage: str
    status: Literal["ok", "warn", "block", "skip"] = "ok"
    summary: str
    formula: str | None = None
    detail: dict[str, Any] = Field(default_factory=dict)
    duration_ms: float = 0.0
    timestamp: str


class AskResponse(BaseModel):
    """Provenance envelope returned by POST /ask."""

    request_id: str
    question: str
    answer: str
    claims: list[Claim] = Field(default_factory=list)
    refusals: list[Refusal] = Field(default_factory=list)
    symbol_status: list[SymbolStatus] = Field(default_factory=list)
    guardrail_verdicts: list[GuardrailVerdictRecord] = Field(default_factory=list)
    trace: list[ExecutionTraceStep] = Field(default_factory=list)
    confidence: ConfidenceLevel
    model_provider: str | None = None
    model_name: str | None = None
    trust_tier: TrustTier | None = None
    fallback_used: bool = False
    latency_ms: float = 0.0
    llm_latency_ms: float = 0.0
    data_mode: Literal["live_mcp", "replay_fixture", "none"] = "none"


class ProvenanceLogRecord(BaseModel):
    """Stored audit entry for a single MCP tool invocation."""

    id: str
    server_url: str
    tool_name: str
    arguments: dict[str, Any]
    raw_request: dict[str, Any]
    raw_response: dict[str, Any]
    http_status: int | None
    duration_ms: float
    raw_hash: str
    as_of: str | None
    fetched_at: datetime


class AuditRecord(BaseModel):
    """Full audit record returned by GET /audit/{request_id}."""

    request_id: str
    question_normalised: str
    question_hash: str
    created_at: datetime
    response: dict[str, Any] | None = None
    provenance: list[ProvenanceLogRecord] = Field(default_factory=list)
    guardrail_verdicts: list[GuardrailVerdictRecord] = Field(default_factory=list)


class EndpointHealth(BaseModel):
    """Live health/cooldown status for a configured LLM endpoint."""

    endpoint_id: str
    provider: str
    model: str
    base_url: str
    trust_tier: str
    status: Literal["healthy", "cooldown", "unhealthy", "unknown"]
    cooldown_remaining_s: int = 0
    last_checked_at: str | None = None
    last_error: str | None = None
    latency_ms: float | None = None


class MCPServerHealth(BaseModel):
    """Discovery/connectivity snapshot for an NSE MCP endpoint."""

    name: str
    url: str
    transport: str
    status: Literal["ok", "degraded", "unreachable", "replay"]
    tool_count: int = 0
    manifest_version: str | None = None
    last_error: str | None = None


class HealthResponse(BaseModel):
    """Payload returned by GET /healthz."""

    status: Literal["ok", "degraded"]
    service: str
    version: str
    mcp_servers: list[MCPServerHealth] = Field(default_factory=list)
    llm_endpoints: list[EndpointHealth] = Field(default_factory=list)
    timestamp: str


class ReadyResponse(BaseModel):
    """Payload returned by GET /readyz."""

    ready: bool
    checks: dict[str, str]
    timestamp: str


class EvalJobRequest(BaseModel):
    """Enqueue an async evaluation job on Redis Streams."""

    models: list[str] = Field(min_length=1)
    question_limit: int | None = Field(default=None, ge=1, le=200)
    use_replay: bool = False
    seed: int = 42


class EvalJobStatus(BaseModel):
    """Status view for an enqueued evaluation job."""

    job_id: str
    status: Literal["queued", "running", "completed", "failed"]
    models: list[str]
    progress: dict[str, Any] = Field(default_factory=dict)
    created_at: str
    updated_at: str
    error: str | None = None

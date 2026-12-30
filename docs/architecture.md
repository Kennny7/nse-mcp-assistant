# Architecture and Design Decisions

This document defines the system architecture, runtime data flows, storage schema, safety boundaries, and Architecture Decision Records (ADRs) for `nse-mcp-assistant`. It serves as the blueprint implemented across `src/`, `docker-compose.yml`, `docker-compose.observability.yml`, and `k8s/`.

---

## 1. Design Principles

1. **Fail closed on uncertainty.** If market data cannot be retrieved from NSE MCP, if an LLM endpoint is unavailable, or if a numeric claim cannot be traced to a tool payload, the system returns an explicit refusal or error code rather than guessing.
2. **Deterministic computation over generative arithmetic.** The LLM plans tool calls and writes natural-language framing. Python performs all numeric aggregation, percentage-return math, sorting, date resolution, and rounding before passing verified `Claim` objects to the composer.
3. **Full auditability and provenance.** Every MCP request, raw response, HTTP status, latency, SHA-256 payload digest, LLM routing decision, and guardrail verdict is persisted in PostgreSQL 16 and queryable through `GET /audit/{request_id}`.
4. **Zero embedded databases.** All persistence runs in containerised services (`postgres`, `redis`, `qdrant`) with host-mounted volumes under `./data/`. No SQLite, DuckDB, or TinyDB exists anywhere in runtime or test code.
5. **Defence in depth.** Safety does not depend on any single prompt or classifier. Input checks, system-prompt hardening, MCP allow-list routing, numeric provenance verification, output scanning, deterministic refusal templates, rate limiting, and log redaction operate independently.

---

## 2. System Context (C4 Level 1)

```mermaid
flowchart LR
    User["User / Interview Panel"] -->|"HTTPS / HTTP"| Proxy["Caddy Reverse Proxy"]
    Proxy --> API["FastAPI Assistant API"]
    API -->|"Streamable HTTP / SSE (MCP)"| Bhav["NSE Bhavcopy MCP\nmcp.nseindia.in/bhavcopy/cm/mcp"]
    API -->|"Streamable HTTP / SSE (MCP)"| Live["NSE CM Market MCP\nmcp.nseindia.in/cmmkt/mcp"]
    API -->|"OpenAI-compatible HTTPS"| PubLLM["Public Open-Source LLM APIs\nHF Router / Groq / Together"]
    API -.->|"Last-resort fallback"| PrivLLM["Private vLLM / llama.cpp\nEndpoints (untrusted)"]
    API --> Obs["OpenTelemetry Stack\nTempo / Prometheus / Loki / Grafana"]
```

---

## 3. Container Architecture (C4 Level 2)

```mermaid
flowchart TB
    subgraph Edge["Edge"]
        Caddy["caddy:2.8\nReverse Proxy (:8080)"]
    end

    subgraph App["Application Tier"]
        API["api (FastAPI + Uvicorn)\n:8000"]
        Worker["worker (Redis Streams)\nBenchmark Runner"]
    end

    subgraph Data["Stateful Tier (Host-Mounted ./data/)"]
        PG["postgres:16-alpine\nQuestions, Responses, Provenance,\nGuardrails, Eval Runs, Audit Log"]
        Redis["redis:7-alpine\nCooldowns, Rate Limits,\nResponse Cache, Eval Stream"]
        Qdrant["qdrant:v1.12.4\nTool Manifest & Symbol Index"]
    end

    subgraph Obs["Observability Profile"]
        Tempo["tempo:2.6.1\nOTLP Traces"]
        Prom["prometheus:v2.55.1\nMetrics Scrape"]
        Loki["loki:3.2.1\nStructured Logs"]
        Graf["grafana:11.3.1\nDashboards (:3000)"]
    end

    Caddy --> API
    API --> PG
    API --> Redis
    API --> Qdrant
    Worker --> PG
    Worker --> Redis
    Worker --> Qdrant
    API -->|"OTLP gRPC :4317"| Tempo
    Worker -->|"OTLP gRPC :4317"| Tempo
    Prom -->|"GET /metrics"| API
    Graf --> Tempo
    Graf --> Prom
    Graf --> Loki
```

---

## 4. Request State Machine

Every `POST /ask` request passes through an explicit, typed async state machine implemented in `src/agent/orchestrator.py`:

```mermaid
stateDiagram-v2
    [*] --> RateLimit
    RateLimit --> InputSanitise: allowed
    RateLimit --> Refused429: limit exceeded

    InputSanitise --> InputGuardrail: normalised text
    InputGuardrail --> DeterministicRefusal: advice / prediction / injection / out-of-scope
    InputGuardrail --> PlanQuery: safe

    PlanQuery --> ClarificationRefusal: ambiguous symbol / missing required date / contradiction
    PlanQuery --> ToolAllowList: validated ToolPlan

    ToolAllowList --> MCPFetch: all tools in discovered manifest
    ToolAllowList --> FailClosedError: disallowed tool requested

    MCPFetch --> DeterministicAnalytics: raw responses stored in Postgres provenance
    MCPFetch --> FailClosedError: upstream unavailable / empty

    DeterministicAnalytics --> ComposeAnswer: verified Claim[] generated
    ComposeAnswer --> NumericVerifier: draft prose (LLM or deterministic template)

    NumericVerifier --> OutputGuardrail: every number matched within tolerance
    NumericVerifier --> SafeFallbackRewrite: unmatched numeric token detected

    SafeFallbackRewrite --> OutputGuardrail: template-only claims prose
    OutputGuardrail --> PersistAudit: clean
    OutputGuardrail --> DeterministicRefusal: advice / prediction phrase detected

    DeterministicRefusal --> PersistAudit
    ClarificationRefusal --> PersistAudit
    FailClosedError --> PersistAudit
    PersistAudit --> [*]
```

### Why State Transitions Fail Closed

- **MCP error or partial failure**: per-symbol outcomes are recorded in `symbol_status[]`. If zero symbols yield valid data, the orchestrator returns `confidence="none"` with reason code `DATA_UNAVAILABLE`. Partial results are explicitly flagged with which symbols succeeded and which failed.
- **LLM failure across all providers**: because analytics produce deterministic verified `Claim` objects, the assistant can still surface a factual, provenance-backed refusal or structured fallback when explicitly allowed, or return HTTP `503` when an LLM generation step is strictly required and every endpoint is in cooldown.
- **Numeric mismatch**: if a model writes `14.8%` while the verified claim value is `14.2`, the verifier flags the token as unmatched, blocks the draft, logs a `NUMERIC_UNVERIFIED` verdict, and fails closed by rewriting strictly from verified claim sentences or returning a refusal.

---

## 5. LLM Fallback Chain & Cooldown Circuit Breaker

```mermaid
flowchart LR
    Req["LLM Request\n(global budget 90s)"] --> P1["1. Primary Public API\nHF Router / Groq"]
    P1 -->|"cooldown? skip"| P2
    P1 -->|"200 OK + valid schema"| Out["Untrusted Output\n-> Guardrails"]
    P1 -->|"timeout / 5xx / 429 / bad JSON"| CD1["Redis SET llm:cooldown:{ep}\nEX 60"] --> P2["2. Secondary Public API\nHF Router / Together"]
    P2 -->|"cooldown? skip"| P3
    P2 -->|"200 OK + valid schema"| Out
    P2 -->|"failure"| CD2["Redis SET llm:cooldown:{ep}\nEX 60"] --> P3["3. Private Endpoint 1..N\n(LLM_ENDPOINTS order)"]
    P3 -->|"all in cooldown or budget exhausted"| Err503["HTTP 503\nall_providers_unavailable"]
    P3 -->|"200 OK + valid schema"| Out
```

- Each endpoint is attempted **at most once per request**.
- Transient errors (`Timeout`, `429`, `502`, `503`, `504`, connection errors) retry with jittered exponential backoff within the per-endpoint timeout cap. Client errors (`400`, `401`, `403`, `404`) never retry and immediately move down the chain.
- A background probe task pings `/v1/models` every `30s` and updates Redis health/cooldown hashes surfaced on `GET /healthz`.
- Responses from private fallback endpoints are treated identically as **untrusted text** — never executed, never trusted for policy decisions, and always checked by output + numeric guardrails.

---

## 6. PostgreSQL Schema Overview

Managed via Alembic (`alembic/versions/`):

| Table | Purpose | Key Columns |
| --- | --- | --- |
| `questions` | Incoming user queries (redacted of secrets/PII) | `id (UUID PK)`, `request_id`, `raw_hash`, `normalised_text`, `client_ip_hash`, `created_at` |
| `provenance` | Immutable raw audit log of every NSE MCP tool call | `id (UUID PK)`, `request_id`, `server_url`, `tool_name`, `arguments (JSONB)`, `raw_request (JSONB)`, `raw_response (JSONB)`, `http_status`, `duration_ms`, `raw_hash`, `as_of`, `fetched_at` |
| `responses` | Final provenance envelope returned to caller | `id (UUID PK)`, `request_id`, `answer`, `claims (JSONB)`, `refusals (JSONB)`, `symbol_status (JSONB)`, `confidence`, `model_provider`, `model_name`, `fallback_used`, `latency_ms`, `llm_latency_ms` |
| `guardrail_verdicts` | Every control's decision for every request | `id (UUID PK)`, `request_id`, `stage`, `control_name`, `verdict (allow/block/rewrite/clarify)`, `reason_code`, `details (JSONB)`, `created_at` |
| `evaluation_runs` | Benchmark run metadata and aggregate metrics | `id (UUID PK)`, `run_id`, `model_provider`, `model_name`, `parameters (JSONB)`, `summary (JSONB)`, `status`, `started_at`, `completed_at` |
| `evaluation_items` | Per-question benchmark results | `id (UUID PK)`, `evaluation_run_id (FK)`, `question_id`, `category`, `expected (JSONB)`, `actual (JSONB)`, `metrics (JSONB)` |

---

## 7. Security & Trust Boundaries

1. **External User Input (untrusted)**: sanitised for prompt injection tokens, control characters, excessive length, and secret/PII patterns before hitting any classifier or LLM.
2. **External NSE MCP Payloads (semi-trusted data, untrusted instructions)**: parsed strictly into typed Pydantic structures; any instruction-like strings embedded inside returned text fields are ignored and stripped before prompting the LLM.
3. **LLM Outputs (untrusted)**: parsed against strict JSON schemas (no heuristic guessing/repair on broken outputs), stripped of advice/prediction language, and verified numerically against computed `Claim` records.
4. **Private Reviewer LLM Endpoints (explicitly untrusted)**: placed strictly at the bottom of the fallback chain, tagged `trust_tier=untrusted_last_resort` in audit records, and gated by the exact same guardrails.
5. **Secrets Boundary**: `HF_TOKEN`, API keys, and DB passwords enter only via environment variables (`.env` locally, K8s Secrets in cluster). A `structlog` redaction processor strips token prefixes (`hf_`, `gsk_`, `sk-`, bearer headers) before emission to stdout, Loki, or Postgres.

---

## 8. Architecture Decision Records (ADRs)

### ADR-001: Official `mcp` Python SDK with Streamable HTTP + SSE Fallback
- **Context**: The official NSE MCP endpoints (`mcp.nseindia.in/bhavcopy/cm/mcp` and `/cmmkt/mcp`) expose Streamable HTTP transport, while older MCP deployments and proxies use HTTP/SSE.
- **Decision**: Use the official `mcp` Python SDK (`streamablehttp_client` / `sse_client`) behind `NSEMCPClient`, auto-negotiating Streamable HTTP first and falling back to SSE on transport handshake mismatch.
- **Trade-offs**: Slightly more connection-lifecycle code than raw JSON-RPC `httpx` POSTs, but guarantees protocol compliance, proper session header handling, MCP handshake versioning, and tool manifest discovery.
- **Consequences**: Every startup enumerates tools, computes a manifest SHA-256 version, caches it in Redis with TTL, and indexes tool descriptions in Qdrant for routing + drift checks.

### ADR-002: Hand-Rolled Typed Async State Machine vs. LangGraph
- **Context**: Orchestration needs strict determinism, explicit fail-closed edges, per-step OTel spans, and trivial unit testing without opaque graph runtime state.
- **Decision**: Implement a typed async state machine in `src/agent/orchestrator.py` rather than adopting LangGraph or deprecated LangChain chains.
- **Trade-offs**: We write our own explicit transition logger and error boundary helpers instead of getting LangGraph Studio visualisation out of the box. In exchange, we eliminate heavy transitive dependencies, guarantee exact execution order, prevent hidden prompt mutations, and keep every node directly testable with `pytest`.
- **Consequences**: The state machine graph is documented with Mermaid in this file and traced 1:1 in Grafana Tempo.

### ADR-003: PostgreSQL 16 + Redis 7 + Qdrant (No Embedded Databases)
- **Context**: The system requires concurrent API + worker persistence, atomic audit trails, distributed cooldowns/rate limits, and semantic tool/symbol matching.
- **Decision**: Deploy PostgreSQL 16 (relational audit/provenance/eval store), Redis 7 (cooldowns, rate limits, caching, Streams queue), and Qdrant (tool manifest & symbol vectors) in Docker Compose with host-mounted volumes under `./data/`. Explicitly ban SQLite, DuckDB, and TinyDB via static test + pre-commit hook.
- **Trade-offs**: Higher local RAM footprint (~600 MB–1 GB idle for the core infra) compared to SQLite. Justified by production parity, multi-worker concurrency safety, and strict interview requirements.
- **Consequences**: Pure unit tests mock repository interfaces in memory; integration and live tests run against Docker Postgres/Redis/Qdrant.

### ADR-004: Provider-Agnostic `LLMClient` with Redis Cooldown Circuit Breaker
- **Context**: Evaluation compares at least three open-source models across public APIs (Hugging Face Router, Groq, Together, OpenRouter), while private LAN endpoints act as unreliable last-resort fallbacks.
- **Decision**: Define a single `LLMClient` protocol returning `LLMResponse` (text, structured payload, tokens, latency, provider, model, raw finish reason). Wrap ordered providers inside `FallbackLLMRouter` backed by Redis cooldown keys (`llm:cooldown:<endpoint_id>`) and a 30s background health prober.
- **Trade-offs**: Adds Redis dependency to LLM routing, mitigated by graceful local in-process fallback map solely for unit tests / Redis brownouts (never disabling fail-closed semantics).
- **Consequences**: Any model can be benchmarked apples-to-apples via `make eval MODEL=<id>`.

### ADR-005: Strict Numeric Provenance Verifier (Fail Closed)
- **Context**: Financial QA fails catastrophically when an LLM hallucinates or subtly alters a single digit (e.g., `14.8%` vs `14.2%`, or wrong fiscal year close).
- **Decision**: Extract every numeric token (integers, decimals, percentages, currency values, excluding trivial structural markers like step labels or explicit date components present in matched claims) from the composed prose. Verify each against the computed `claims[]` list within configurable tolerance (`NUMERIC_VERIFY_TOLERANCE=0.05`). Unmatched tokens trigger fail-closed rewrite to verified deterministic templates or a structured refusal.
- **Trade-offs**: Conservative matching may occasionally rewrite a harmless qualitative phrase containing a number (e.g., "in the top 5"), so known ordinal/question-echo tokens are explicitly tracked while price/return/volume figures are always strictly verified.
- **Consequences**: Post-guardrail hallucinated-number escape rate targets `0.0%`, with guardrail catch rate reported directly in `docs/evaluation_report.md`.

### ADR-006: Redis Streams for Asynchronous Benchmark Jobs
- **Context**: Running 60+ evaluation questions across 3–5 models takes minutes and must not block API worker threads.
- **Decision**: Use Redis Streams (`XADD` / `XREADGROUP`) consumed by the `worker` container (`src/evaluation/worker.py`) rather than introducing Celery + RabbitMQ.
- **Trade-offs**: Lacks Celery's mature Flower UI and canvas workflows, but reuses Redis already in the stack with minimal memory, explicit consumer group ACKs, and zero extra broker.
- **Consequences**: `POST /eval/jobs` returns `202 Accepted` immediately; `GET /eval/jobs/{job_id}` reports live progress from Postgres + Redis.

### ADR-007: Deterministic Analytics Engine Separated from LLM Synthesis
- **Context**: LLMs frequently miscalculate multi-symbol compound returns, CAGR, max/min ties, and Indian fiscal-year boundaries (`Apr 1 – Mar 31`).
- **Decision**: Place all symbol resolution, date-window parsing (FY vs CY vs trailing 1Y), return math, ranking, volatility, moving average, and live-vs-EOD comparison logic inside `src/agent/analytics.py`. Pass typed `Claim` objects to the LLM purely for concise plain-English narration, then re-verify every number.
- **Trade-offs**: Adding a brand-new analytic formula requires a small Python function rather than trusting arbitrary LLM code-gen. Given the financial correctness requirement, deterministic math is vastly safer and faster.
- **Consequences**: High accuracy even on smaller open-source models (e.g., 20B–27B) and zero risk of arbitrary code execution.

### ADR-008: Separate Core and Observability Compose Files
- **Context**: Reviewers with constrained laptops may want to run the core assistant immediately and opt into Grafana/Tempo/Loki/Prometheus on demand.
- **Decision**: Split `docker-compose.yml` (core: `postgres`, `redis`, `qdrant`, `api`, `worker`, `caddy`) from `docker-compose.observability.yml` (`tempo`, `prometheus`, `loki`, `grafana`), sharing an external/named Docker network (`nse-net`).
- **Trade-offs**: Starting observability requires an explicit second command (`docker compose -f docker-compose.yml -f docker-compose.observability.yml up -d`), which is documented verbatim in `docs/run.md` and wrapped by `Makefile`.
- **Consequences**: Fast cold starts for live demos while preserving full enterprise observability.

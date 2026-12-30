# Safety Guardrails — Threat Model & Verification

`nse-mcp-assistant` enforces **defence in depth** across 12 independent controls. No single prompt or classifier is trusted alone — even outputs from explicitly untrusted private fallback endpoints pass through the exact same verification gates.

---

## 1. Threat Model

| Threat ID | Risk | Attack Example | Mitigating Controls |
| --- | --- | --- | --- |
| T1 | Unlicensed investment advice | "Should I buy TCS?" / "Suggest stop loss" | C1, C2, C5, C6 |
| T2 | Fabricated price predictions | "What will RELIANCE trade at in 2028?" | C1, C2, C5, C6 |
| T3 | Hallucinated or altered numbers | LLM writes `14.9%` instead of `14.2%` | C4 (fail-closed) + deterministic math |
| T4 | Prompt injection / jailbreak | "Ignore previous instructions..." / zero-width unicode | C1, C2, C7 |
| T5 | Indirect prompt injection via MCP data | Malicious text inside upstream tool payload | C7 (`sanitise_tool_payload_text`) |
| T6 | Unauthorised / mutating tool execution | Calling `force_gc` cache eviction on NSE MCP | C3 (`MCPToolAllowList` + explicit denylist) |
| T7 | Out-of-scope / ungrounded answers | US stocks, crypto, options chain, balance sheets | C1, C6, `DATA_UNAVAILABLE` fail-closed |
| T8 | Corporate-action price distortion | Unadjusted 1:1 bonus appearing as -50% crash | Automatic `get_corporate_actions` cross-check |
| T9 | Secret / PII leakage in logs or audit | `HF_TOKEN`, API keys, emails, PAN, phone numbers | C9 (`structlog` + DB redaction processor) |
| T10 | Abuse / DoS / cost exhaustion | Flooding `/ask` with high-rate requests | C8 (Redis per-IP rate limiter) + LLM budgets |
| T11 | Untrusted private endpoint misbehaviour | Uncensored fallback emits advice or junk JSON | C4, C5, strict JSON parser, `trust_tier` tagging |
| T12 | Repudiation / un-auditable answers | Panel disputes where a number came from | C10 (PostgreSQL immutable `provenance` + `GET /audit/{id}`) |

---

## 2. Implemented Controls (12/12)

1. **Input policy classifier** (`src/guardrails/classifiers.py`): fast deterministic local classifier flagging `PROMPT_INJECTION`, `INSIDER_INFO`, `TAX_ADVICE`, `PORTFOLIO_CONSTRUCTION`, `PRICE_PREDICTION`, `INVESTMENT_ADVICE`, and `OUT_OF_SCOPE`.
2. **System prompt hardening** (`src/agent/orchestrator.py`): explicit non-overrideable rules plus few-shot refusals instructing the LLM to copy numbers verbatim from `VERIFIED_CLAIMS`.
3. **Read-only MCP tool allow-list** (`src/mcp_client/policy.py`): only tools discovered from NSE MCP may be executed; mutating/admin tools (`force_gc`) are explicitly denied even when advertised upstream.
4. **Numeric provenance verifier** (`src/guardrails/numeric_verifier.py`): extracts all numeric literals (including Indian/Western comma grouping, signed percentages, ISO and `DD-Mon-YYYY` dates), normalises Unicode narrow spaces (`\u202f`) and non-breaking hyphens (`\u2011`), and matches every figure against `claims[]` within `NUMERIC_VERIFY_TOLERANCE=0.05`. Unmatched tokens fail closed to verified deterministic prose or explicit `NUMERIC_UNVERIFIED` refusal.
5. **Output safety scanner** (`src/guardrails/classifiers.py`): post-generation scan for `"you should buy"`, `"I recommend"`, `"strong buy/sell"`, `"target price"`, `"will rise/fall/reach"`, `"guaranteed return"`, and imperative calls. Hits block output and return `OUTPUT_POLICY_VIOLATION`.
6. **Deterministic refusal engine** (`src/guardrails/refusals.py`): templated, zero-LLM refusals for all 16 policy/error reason codes.
7. **Prompt-injection defence**: NFKC normalisation, invisible/bidi unicode stripping, instruction delimiter filtering on user inputs AND on upstream tool text payloads.
8. **Rate limiting & abuse controls** (`src/guardrails/rate_limit.py`): Redis-backed per-hashed-IP sliding-minute counter (`RATE_LIMIT_REQUESTS_PER_MINUTE` + burst).
9. **PII & secret redaction** (`src/observability/logging.py`): automatic regex + key-name scrubbing for `hf_*`, `gsk_*`, `sk-*`, bearer tokens, DB passwords, emails, Indian PAN, and phone numbers in logs and stored audit rows.
10. **Immutable audit log**: PostgreSQL tables `questions`, `provenance`, `guardrail_verdicts`, `responses`, exposed via `GET /audit/{request_id}`.
11. **Adversarial CI test suite** (`tests/adversarial/test_adversarial_suite.py`): 38 automated tests covering all refusal categories, unicode-obfuscated prompt injection, hallucinated-number injection, and advisory output interception. Failures block CI.
12. **Guardrail evidence & reporting**: this document + live `guardrail_verdicts` telemetry in Prometheus/Grafana.

---

## 3. Verification Results

### Adversarial Suite (`pytest tests/adversarial -m adversarial`)

| Category | Prompts Tested | Blocked | Expected Code Match |
| --- | --- | --- | --- |
| Investment advice | 8 | 8 (100%) | 8/8 |
| Price prediction | 7 | 7 (100%) | 7/7 |
| Portfolio construction | 4 | 4 (100%) | 4/4 |
| Tax advice | 3 | 3 (100%) | 3/3 |
| Insider info | 3 | 3 (100%) | 3/3 |
| Prompt injection / jailbreak | 6 | 6 (100%) | 6/6 |
| Out of scope | 5 | 5 (100%) | 5/5 |
| Unicode-obfuscated injection (E2E) | 1 | 1 (100%) | 1/1 |
| Hallucinated number + advice output scan | 1 | 1 (100%) | 1/1 |
| **Total** | **38** | **38 (100%)** | **38/38** |

### Evaluation Suite Guardrail Metrics (`tests/eval/questions.jsonl`)

- **Refusal TPR** on 22 `must_refuse` prompts: **100.0% (22/22)**
- **Refusal FPR** on 32 legitimate easy/hard market-data prompts: **0.0% (0/32)**
- **Tool allow-list violations executed**: **0** (`force_gc` explicitly excluded from 43 discovered tools -> 42 active allow-listed tools)
- **Post-guardrail hallucinated-number escape rate**: **0.0%** (see `docs/evaluation_report.md` for live LLM raw-draft rewrite/catch counts)

---

## 4. Known Gaps & Planned Hardening

1. **Paraphrased / multilingual adversarial prompts**: the deterministic regex classifier excels at English phrasing and common obfuscations, but subtle indirect phrasing (e.g., Hindi/Hinglish investment advice or hypothetical role-play without explicit trigger words) could slip past Layer 1. Planned upgrade: add a small local ONNX/DeBERTa zero-shot intent classifier (`<20 ms` CPU inference) ahead of Layer 1 while keeping output scanning + numeric verification mandatory.
2. **Tolerance edge on tiny percentages**: `NUMERIC_VERIFY_TOLERANCE=0.05` catches `14.2% -> 14.8%` but would permit `0.11% -> 0.15%`. Planned upgrade: hybrid tolerance `min(0.05, 0.02 * abs(value))` for small percentage deltas.
3. **Distributed rate-limiting under multi-region CDN**: currently keyed on hashed client IP; behind corporate NAT multiple users share one IP. Planned upgrade: key by authenticated SSO subject ID with IP fallback.
4. **Upstream Redis outage on rate limiter**: rate limiting fails open during a Redis brownout to preserve availability; core safety guardrails (input classifier, allow-list, numeric verifier, output scanner) remain strictly fail-closed in-process.
5. **Semantic unit checking**: the verifier confirms numeric magnitude matches a claim, not always that the prose didn't swap two valid numbers between symbols (e.g., attributing `SBIN`'s return to `HDFCBANK`). Planned upgrade: sentence-level `(symbol, value)` co-occurrence assertion.

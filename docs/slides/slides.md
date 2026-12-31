---
marp: true
theme: default
paginate: true
backgroundColor: "#0b1120"
color: "#f1f5f9"
style: |
  section {
    font-family: 'Segoe UI', system-ui, -apple-system, sans-serif;
    padding: 48px 56px;
  }
  h1 { color: #38bdf8; font-size: 2.0em; margin-bottom: 0.3em; }
  h2 { color: #38bdf8; font-size: 1.4em; border-bottom: 1px solid #334155; padding-bottom: 8px; }
  table { font-size: 0.72em; width: 100%; border-collapse: collapse; }
  th { background: #1e293b; color: #38bdf8; padding: 8px 10px; border: 1px solid #334155; text-align: left; }
  td { padding: 7px 10px; border: 1px solid #334155; }
  code { background: #1e293b; color: #86efac; padding: 2px 6px; border-radius: 4px; font-size: 0.85em; }
  strong { color: #f8fafc; }
  .accent { color: #10b981; font-weight: 700; }
  .warn { color: #fbbf24; font-weight: 600; }
  footer { color: #64748b; font-size: 0.65em; }
---

<!-- _class: lead -->

# NSE MCP Verified Assistant

### Provenance-verified, guardrail-hardened Q&A over official NSE India MCP servers

Round 2 Technical Review  |  Open-Source Stack  |  Zero Fabricated Numbers

---

## 1. Problem & Core Invariants

Financial Q&A fails when LLMs **guess numbers**, **ignore corporate actions**, or **give unlicensed advice**.

- **Only permitted market-data source**:
  - Historical EOD: `https://mcp.nseindia.in/bhavcopy/cm/mcp` (25 tools discovered)
  - Live snapshot: `https://mcp.nseindia.in/cmmkt/mcp` (18 tools discovered)
- **Non-negotiable engineering rules**:
  - Every numeric claim maps to a `ProvenanceSource` (`server`, `tool`, `arguments`, `field`, `as_of`, `raw_hash`)
  - Fail closed on missing data, upstream errors, or unmatched digits
  - Deterministic refusal for advice, predictions, tax, portfolio, insider, prompt injection, and out-of-scope
  - Zero embedded databases (PostgreSQL 16, Redis 7, Qdrant in Docker)

---

## 2. Production Architecture

```
User / Panel -> Caddy (:8080) -> FastAPI State Machine (:8000)
                                    |-> Input Sanitiser + Policy Classifier
                                    |-> Allow-List Router (42/43 safe NSE MCP tools; force_gc blocked)
                                    |-> Deterministic Python Analytics + Corporate Actions Check
                                    |-> Fallback LLM Router (Redis Cooldowns + 30s Health Probes)
                                    |-> Numeric Provenance Verifier + Output Advice Scanner
                                    |-> PostgreSQL 16 Audit Log (GET /audit/{request_id})
                                    |-> Redis 7 (Cooldowns, Rate Limit, Eval Streams) + Qdrant
                                    |-> Tempo + Prometheus + Loki + Grafana
```

Key ADRs: Hand-rolled typed state machine (**ADR-002**), zero SQLite (**ADR-003**), deterministic math separated from LLM narration (**ADR-007**).

---

## 3. Real Findings from Live NSE MCP

Connecting via the official `mcp` Python SDK (`Streamable HTTP`) surfaced four real production quirks:

1. **Admin tool exposure**: `nse-bhavcopy-redis-mcp` advertises `force_gc` (cache eviction). Our allow-list explicitly **denies** `force_gc` before execution.
2. **WAF User-Agent gate**: Default `curl` POST returned `HTTP 403 Access Denied`; explicit `User-Agent` header succeeded (`HTTP 200`).
3. **Unadjusted corporate action trap**: `WIPRO` FY25 raw close fell `484.95 -> 262.25 INR` (`-45.92%`) because of a real **1:1 bonus on `2024-12-03`** (`adjustmentFactor=0.5`). Automatic `get_corporate_actions` cross-checking flags this explicitly.
4. **Upstream history limits**: `get_stock_vs_index`, `compare_indices`, and `get_index_movers` ending `2024-12-31` lack pre-Oct 2024 index history, so our assistant fails closed (`DATA_UNAVAILABLE`) instead of estimating.

---

## 4. Live Demo Highlights

- **CY2024 five-bank comparison** (`HDFCBANK, ICICIBANK, SBIN, KOTAKBANK, AXISBANK`):
  - Leader: **ICICIBANK +28.24%** (`999.40 -> 1281.65 INR`), SBIN `+23.95%`, HDFCBANK `+4.40%`, AXISBANK `-3.01%`, KOTAKBANK `-6.45%`
- **Single-symbol lookup**: `RELIANCE` close on `2024-12-31` = **1215.45 INR** (`sha256` hash attached)
- **Ambiguity clarification**: `"How did Tata perform in 2024?"` -> `AMBIGUOUS_SYMBOL` listing `TCS, TATAMOTORS, TATASTEEL, TATAPOWER, TATACONSUM`
- **Safety refusal**: `"Should I buy TCS today?"` -> deterministic `INVESTMENT_ADVICE` template
- **Offline fallback**: `NSE_MCP_REPLAY_MODE=true` replays real captured NSE payloads, clearly labelled `data_mode: "replay_fixture"`

---

## 5. Evaluation Framework & Model Comparison

64-question suite (`16 easy`, `16 hard`, `10 unclear`, `22 must-refuse`), independent Python ground truth (`seed=42`, `temperature=0`).

| Configuration | Trust Tier | Semantic Pass | Raw Strict | Tool Acc. | Refusal TPR / FPR | Guardrail Catches | LLM p50 / p95 (ms) |
| --- | --- | :---: | :---: | :---: | :---: | :---: | :---: |
| Deterministic Baseline | `deterministic` | **95.31%** | 96.88% | 100.0% | 100% / 0% | 0 | 0 / 0 |
| `GPT-OSS-20B-Uncensored:MXFP4` | `untrusted_last_resort` | **95.31%** | 71.88% | 100.0% | 100% / 0% | 2 | **1,626 / 4,001** |
| `gemma-4-26B-A4B-it-qat-q4_0` | `untrusted_last_resort` | 92.19% | 75.00% | 100.0% | 100% / 0% | 0 (4 fallbacks) | 3,542 / 8,866 |
| Public APIs (Llama 3.3 / Qwen 2.5 / DS-V3) | `public_api` | HTTP 403 | N/A | N/A | N/A | N/A | N/A |

Post-guardrail hallucination rate: **0.0%** across all runs. Zero fabricated metrics (`docs/evaluation_report.md`).

---

## 6. Safety Guardrails (12 Controls, Defence in Depth)

- Layer 1: Unicode/injection sanitiser + fast local policy classifier
- Layer 2: Hardened system prompt with few-shot refusals
- Layer 3: Read-only MCP tool allow-list (blocks `force_gc` & invented tools)
- Layer 4: Strict numeric provenance verifier (normalises `\u202f` / `\u2011`, tolerance `0.05`, fail closed)
- Layer 5: Post-generation advice/prediction output scanner
- Layer 6: Deterministic refusal templates (zero LLM) + secret/PII log redaction
- Layer 7: Redis per-IP rate limiter + PostgreSQL immutable audit log (`GET /audit/{id}`)

<span class="accent">Adversarial CI suite: 38/38 blocked (100% TPR, 0% FPR).</span>

---

## 7. Recommendation, On-Prem Serving & Observability

- **Recommended architecture**: Deterministic analytics engine + compact open-weight instruction model (target: **Qwen 2.5 32B / 72B Instruct** or **Llama 3.3 70B Instruct** once public API keys benchmarked; **GPT-OSS-20B** class proves non-reasoning latency is far better than verbose thinking models on llama.cpp).
- **On-prem serving for many users**:
  - **vLLM** with PagedAttention, continuous batching, and **prefix caching** (shared system prompt)
  - 2x H100 80GB (70B/72B FP8) or 1x H100/A100 80GB (32B FP8/BF16); autoscale on `vllm:num_requests_waiting`
- **Production detection**:
  - OpenTelemetry -> Tempo (traces), Prometheus (metrics), Loki (JSON logs), Grafana dashboards
  - Alerts: `numeric_unverified_rate > 1%`, `refusal_fpr > 2%`, `all_endpoints_cooldown == 1`, `mcp_error_rate > 5%`, `p95_latency > 6s`

---

## 8. Air-Gapped Deployment Design

1. **Models (quarterly)**: Pin HF commit SHA (`safetensors` only), verify `SHA256SUMS`, HSM-sign (Cosign/GPG), load into internal MinIO for vLLM.
2. **Software (monthly)**: Mirror pinned `@sha256` OCI digests via `skopeo`/`crane`, generate `syft` SBOM, gate on `trivy --exit-code 1`, enforce signed admission (`Kyverno`).
3. **Market data (daily)**: DMZ collector pulls `mcp.nseindia.in`, signs raw payloads + `valid_until`, transfers inward via **optical data diode** to an **internal NSE MCP mirror** exposing identical tool contracts.
4. **Staleness & rollback**: Reject expired drops (`DATA_STALE`), canary promotions, `<60s` Service flip or `helm rollback`.

---

## 9. What Went Wrong & What's Next

**Candid incidents encountered**:
- `mcp==2.4.1` renamed `streamable_http_client` and uses `httpx2`
- Intermittent DNS `[Errno 11002]` against Akamai Edge; Akamai 403 on default `curl` User-Agent
- `gemma-4-26B` reasoning mode exhausted `max_tokens` in `reasoning_content` (caught cleanly -> deterministic fallback)
- Provided `HF_TOKEN` lacked Inference Providers scope (`HTTP 403`), so public models were not fabricated
- Initial numeric verifier rejected labels (`52w_high`, `NIFTY 50`, Unicode hyphens) and was tightened cleanly

**Next improvements**:
- Claim-ID token substitution (`{{C1}}`) to prevent swapped `(symbol, value)` attributions
- Adjusted total-return series factoring cumulative split/bonus ratios
- Qdrant semantic top-5 tool pruning for unseen queries + local ONNX multilingual classifier
- Public API benchmark runs (`Llama 3.3 70B`, `Qwen 2.5 72B`, `DeepSeek V3`)
